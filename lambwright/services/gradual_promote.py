"""One gradual Promote: split traffic, read the alarms, Demote on trouble."""

from __future__ import annotations

import contextlib
import math
from typing import TYPE_CHECKING, NoReturn

from lambwright.exc import AlarmReadError, ConflictError, PromoteStoppedError
from lambwright.services.alias_alarms import format_number
from lambwright.services.live_move import utc_now

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from lambwright.services.alias_alarms import AliasAlarmGuard
    from lambwright.services.gateway import AliasState, LambdaGateway
    from lambwright.services.live_move import LiveMoveRecorder

#: The Alias a Promote moves.
LIVE = "live"


class GradualPromote:
    """
    Move ``live`` to a new Version in Steps, guarded by the Alias alarms.

    One instance is one run: it holds the percentage reached. After each partial
    Step it checks that nobody else moved ``live``, then reads the alarms. An
    alarm, an unreadable or missing alarm set, or any failure after the first
    split Demotes ``live`` to the recorded prior Version. The message texts are
    the contract of ADR 0010, section "Messages".

    Args:
        gateway: Reads and moves the Alias.
        guard: Reads the alarms on the ``live`` Alias.
        function_name: The Lambda function name.
        version: The Version being Promoted.
        prior: The Version ``live`` pointed at before the Promote began.
        steps: Percentages of traffic for ``version``, increasing, ending in 100,
            with more than one entry.
        interval: Seconds to wait after each partial Step.
        say: Writes a progress line.
        sleep: Waits for a number of seconds.
        revision: The RevisionId the first write sends. Later writes and an
            automatic Demote send the revision the previous write returned.
            Empty sends none.
        recorder: Writes the Live-move tags. ``None`` writes none.
        clock: Returns the UTC time of a Live move. ``None`` uses
            ``datetime.now(timezone.utc)``.
        alias_arn: The Alias ARN from the deciding read. Empty skips the record.

    """

    def __init__(  # noqa: PLR0913
        self,
        gateway: LambdaGateway,
        guard: AliasAlarmGuard,
        *,
        function_name: str,
        version: str,
        prior: str,
        steps: list[int],
        interval: float,
        say: Callable[[str], None],
        sleep: Callable[[float], None],
        revision: str = "",
        recorder: LiveMoveRecorder | None = None,
        clock: Callable[[], datetime] | None = None,
        alias_arn: str = "",
    ) -> None:
        """
        Keep the collaborators and the plan of this Promote.

        Args:
            gateway: Reads and moves the Alias.
            guard: Reads the alarms on the ``live`` Alias.

        Keyword Args:
            function_name: The Lambda function name.
            version: The Version being Promoted.
            prior: The Version ``live`` pointed at before the Promote began.
            steps: Percentages of traffic for ``version``, ending in 100.
            interval: Seconds to wait after each partial Step.
            say: Writes a progress line.
            sleep: Waits for a number of seconds.
            revision: The RevisionId the first write sends. Empty sends none.
            recorder: Writes the Live-move tags. ``None`` writes none.
            clock: Returns the UTC time of a Live move. ``None`` uses
                ``datetime.now(timezone.utc)``.
            alias_arn: The Alias ARN from the deciding read. Empty skips the record.

        """
        #: Reads and moves the Alias.
        self._gateway = gateway
        #: Reads the alarms on the ``live`` Alias.
        self._guard = guard
        #: The Lambda function name.
        self._fn = function_name
        #: The Version being Promoted.
        self._version = version
        #: The Version ``live`` pointed at before the Promote began.
        self._prior = prior
        #: Percentages of traffic for ``version``, ending in 100.
        self._steps = steps
        #: Seconds to wait after each partial Step.
        self._interval = interval
        #: Writes a progress line.
        self._say = say
        #: Waits for a number of seconds.
        self._sleep = sleep
        #: RevisionId the next write sends; each successful write replaces it.
        self._revision = revision
        #: The highest percentage a write was started for; set before the write, so
        #: a failed Demote can over-state the exposure but never under-state it.
        self._pct = 0
        #: Whether a Demote has begun; a run never Demotes twice.
        self._demoting = False
        #: Records a Live move; ``None`` writes no tags.
        self._recorder = recorder
        #: Clock for the Live-move time, read after a successful Alias update.
        self._clock = clock or utc_now
        #: Alias ARN from the deciding read; empty skips the record.
        self._alias_arn = alias_arn

    def run(self) -> None:
        """
        Step ``live`` to the new Version, stopping and Demoting on trouble.

        Raises:
            ConflictError: If ``live`` was changed by someone else during the wait;
                nothing is Demoted.
            PromoteStoppedError: If an alarm fired, the alarms could not be read
                or were gone, or the Demote itself failed.
            BaseException: Whatever failed after the first split. The original
                exception is re-raised after the Demote was attempted; a
                non-``Exception`` ``BaseException`` raised inside the Demote
                itself propagates as it is, and the Demote is not retried.

        """
        partial = self._steps[:-1]
        # Nothing is known to have moved if the first write fails: no Demote.
        self._split(partial[0])
        try:
            self._observe(partial[0])
            for pct in partial[1:]:
                self._split(pct)
                self._observe(pct)
            self._pct = 100
            self._revision = self._gateway.set_alias(
                self._fn, LIVE, self._version, revision=self._revision
            )
        except (ConflictError, PromoteStoppedError):
            raise
        except BaseException as exc:
            if self._demoting:
                raise
            self._demote(str(exc) or type(exc).__name__, exc)
            raise
        else:
            self._record(self._version, self._stamp())
        self._say(f"{self._fn}: live -> {self._version}")

    def _split(self, pct: int) -> None:
        """
        Send ``pct`` percent of ``live``'s traffic to the new Version.

        The write sends the stored revision. A successful write replaces it with
        the revision the update returns.

        Args:
            pct: The percentage for the new Version.

        """
        self._pct = pct
        self._revision = self._gateway.set_alias(
            self._fn,
            LIVE,
            self._prior,
            {self._version: pct / 100},
            revision=self._revision,
        )

    def _observe(self, pct: int) -> None:
        """
        Report a split, wait, then check ``live`` and the alarms.

        Args:
            pct: The percentage just written.

        """
        self._say(f"{self._fn}: {pct}% -> {self._version}")
        self._sleep(self._interval)
        self._assert_unchanged(pct)
        self._check_alarms(pct)

    def _assert_unchanged(self, pct: int) -> None:
        """
        Make sure ``live`` still looks as this Promote left it.

        Args:
            pct: The percentage just written.

        Raises:
            ConflictError: If the primary Version, the routing keys or the weight
                differ from what was written.

        """
        found = self._gateway.get_alias(self._fn, LIVE)
        weight = found.routing.get(self._version)
        unchanged = (
            found.version == self._prior
            and list(found.routing) == [self._version]
            and weight is not None
            and math.isclose(weight, pct / 100, abs_tol=1e-9)
        )
        if unchanged:
            return
        expected = f"version {self._prior} sending {pct}% to version {self._version}"
        msg = (
            f"{self._fn}: live was changed during the Promote, so it was not "
            f"demoted; expected {expected}, found {self._describe_alias(found)}"
        )
        raise ConflictError(msg)

    def _check_alarms(self, pct: int) -> None:
        """
        Read the alarms and stop unless every one is OK or has no data.

        Args:
            pct: The percentage just written.

        """
        where = f"{pct}% of version {self._version}"
        try:
            alarms = self._guard.read(self._fn)
        except AlarmReadError as err:
            self._stop(
                f"could not read the alarms at {where} ({err.code}: {err.message})",
                pct,
            )
        if not alarms:
            self._stop(f"no alarms found for alias {LIVE} at {where}", pct)
        fired = self._guard.fired(alarms)
        if fired:
            self._stop(f"alarm fired at {where}: {', '.join(fired)}", pct)
        self._say(f"{self._fn}: alarms OK at {pct}%")

    def _stop(self, cause: str, pct: int) -> NoReturn:
        """
        Demote ``live``, then end the Promote with the reason.

        Args:
            cause: Why the Promote stops.
            pct: The percentage that was reached.

        Raises:
            PromoteStoppedError: Always; its text says whether the Demote worked.

        """
        self._demote(cause)
        msg = f"{self._fn}: {cause}; demoted live to version {self._prior}"
        raise PromoteStoppedError(
            msg,
            function=self._fn,
            cause=cause,
            pct=pct,
            new=self._version,
            prior=self._prior,
            demote_failed=False,
        )

    def _demote(self, cause: str, original: BaseException | None = None) -> None:
        """
        Point ``live`` back at the prior Version and verify it by reading it.

        The progress line is said first, but a failing ``say`` is ignored so the
        Demote always runs. The write sends the stored revision. A conflicting
        revision is raised as itself and is not retried.

        Args:
            cause: Why the Promote stopped, for the failure text.
            original: The exception that stopped the Promote, if any; a failed
                Demote is chained from it.

        Raises:
            ConflictError: If ``live`` changed, so it was not updated.
            PromoteStoppedError: If the Demote failed or was not seen on read-back.

        """
        self._demoting = True
        # A broken progress sink must not stop the Demote or hide the cause.
        with contextlib.suppress(Exception):
            self._say(f"{self._fn}: demoting live to version {self._prior}")
        try:
            self._revision = self._gateway.set_alias(
                self._fn, LIVE, self._prior, revision=self._revision
            )
            at = self._stamp()
            found = self._gateway.get_alias(self._fn, LIVE)
        except ConflictError:
            raise
        except Exception as exc:  # noqa: BLE001
            failure = self._demote_failed(cause, self._aws_detail(exc))
            raise failure from (exc if original is None else original)
        if found.version != self._prior or found.routing:
            detail = f"live is still {self._describe_alias(found)}"
            raise self._demote_failed(cause, detail) from original
        self._record(self._prior, at)

    def _stamp(self) -> datetime | None:
        """
        Take the Live-move time when a recorder is configured.

        Returns:
            The clock's UTC time, or ``None`` when this run writes no tags.

        """
        if self._recorder is None:
            return None
        return self._clock()

    def _record(self, version: str, at: datetime | None) -> None:
        """
        Record a Live move when this run has a recorder.

        The confirm read inside the recorder is not stored as a revision.

        Args:
            version: The Version ``live`` was left on.
            at: The time the Alias update returned. ``None`` skips the record.

        """
        if self._recorder is None or at is None:
            return
        self._recorder.record(self._fn, self._alias_arn, version, at=at)

    def _demote_failed(self, cause: str, detail: str) -> PromoteStoppedError:
        """
        Build the error for a Demote that did not take.

        Args:
            cause: Why the Promote stopped.
            detail: Why the Demote failed.

        Returns:
            The error to raise.

        """
        text = (
            f"{self._fn}: {cause}, and demoting live to version {self._prior} "
            f"failed ({detail}); live may still send {self._pct}% of traffic "
            f"to version {self._version}"
        )
        return PromoteStoppedError(
            text,
            function=self._fn,
            cause=cause,
            pct=self._pct,
            new=self._version,
            prior=self._prior,
            demote_failed=True,
        )

    @staticmethod
    def _describe_alias(state: AliasState) -> str:
        """
        Say where an Alias points and what routing it carries.

        Args:
            state: The Alias as read.

        Returns:
            For example ``version 3 with no routing`` or
            ``version 2 sending 10% to version 4``.

        """
        if not state.routing:
            return f"version {state.version} with no routing"
        # Versions are digit strings; length then text sorts them numerically.
        sending = ", ".join(
            f"sending {format_number(round(state.routing[v] * 100, 2))}% to version {v}"
            for v in sorted(state.routing, key=lambda v: (len(v), v))
        )
        return f"version {state.version} {sending}"

    @staticmethod
    def _aws_detail(exc: Exception) -> str:
        """
        Name a failure as ``Code: Message`` for an AWS error, else ``Type: text``.

        Args:
            exc: The exception to describe.

        Returns:
            The detail text. The AWS error is read from ``exc.response`` without
            importing botocore.

        """
        response = getattr(exc, "response", None)
        error = response.get("Error") if isinstance(response, dict) else None
        if isinstance(error, dict) and error:
            return f"{error.get('Code', '')}: {error.get('Message', '')}"
        return f"{type(exc).__name__}: {exc}"
