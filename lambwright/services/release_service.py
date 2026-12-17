"""Release, Promote and Demote one Function at a time."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from lambwright.exc import ConflictError, PreflightError, ReleaseError
from lambwright.services.alias_alarms import AliasAlarmGuard
from lambwright.services.gradual_promote import GradualPromote
from lambwright.services.live_move import LiveMoveRecorder, utc_now
from lambwright.services.vpc_binding import VpcBindingClassifier

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import datetime

    from lambwright.models.config import FunctionSpec
    from lambwright.services.gateway import AliasState, CloudWatchGateway, LambdaGateway
    from lambwright.services.preflight import Preflight
    from lambwright.services.secret_pinner import SecretPinner

#: The Alias that Triggers target.
LIVE = "live"


@dataclass(frozen=True)
class ReleaseResult:
    """What a Release did to one Function."""

    function: str
    #: The Version created.
    version: str
    #: The Version live before the Release.
    previous: str
    #: Whether ``live`` now points at ``version``.
    promoted: bool


class ReleaseService:
    """
    Make Versions and move ``live``.

    Args:
        gateway: The Lambda calls.
        progress: Called with one line per step.
        sleep: Used between gradual Steps; replaceable in tests.
        preflight: Checks run before a Release writes anything; ``None`` skips them.
        redact: Masks sensitive Lookup values in every message the service emits.
        pinner: Pins ``ssm:`` references to current versions; ``None`` skips pinning.
        classifier: Compares the ``vpc:`` block with the live binding; ``None`` uses
            a default :py:class:`VpcBindingClassifier`.
        cloudwatch: Reads the alarms on the ``live`` Alias for a gradual Promote;
            ``None`` is fine while every Promote is instant.
        clock: Returns the UTC time of a Live move. ``None`` uses
            ``datetime.now(timezone.utc)``.

    """

    def __init__(  # noqa: PLR0913, PLR0917
        self,
        gateway: LambdaGateway,
        progress: Callable[[str], None] = lambda _: None,
        sleep: Callable[[float], None] = time.sleep,
        preflight: Preflight | None = None,
        redact: Callable[[str], str] = str,
        pinner: SecretPinner | None = None,
        classifier: VpcBindingClassifier | None = None,
        cloudwatch: CloudWatchGateway | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """Store the collaborators."""
        self._gw = gateway
        self._progress = progress
        self._redact = redact
        self._sleep = sleep
        self._preflight = preflight
        #: Pins ``ssm:`` references at Release; ``None`` skips pinning.
        self._pinner = pinner
        #: Decides whether a Release sends ``VpcConfig`` and what it reports.
        self._classifier = classifier or VpcBindingClassifier()
        #: Reads the alarms for a gradual Promote; ``None`` when none is configured.
        self._guard = AliasAlarmGuard(cloudwatch) if cloudwatch is not None else None
        #: Clock for the Live-move time, read after a successful Alias update.
        self._clock = clock or utc_now
        #: Writes Live-move tags after a move that leaves live on one Version.
        self._recorder = LiveMoveRecorder(gateway, self._say)

    def _say(self, text: str) -> None:
        """
        Report one step with sensitive Lookup values masked.

        Args:
            text: The progress line.

        """
        self._progress(self._redact(text))

    def release(
        self,
        spec: FunctionSpec,
        *,
        promote: bool = True,
        expect_live: str | None = None,
        steps: list[int] | None = None,
        interval: float = 300,
    ) -> ReleaseResult:
        """
        Create a Version of one Function and, unless told not to, promote it.

        Steps are validated first, then Preflight's read-only checks run (with the
        alarm checks of a gradual Promote merged in), then Secrets are pinned; all
        happen before any mutating Lambda call. ``live`` is read once after that
        and before the image update. ``--expect-live`` compares that Version, and
        the Promote sends that revision.

        Args:
            spec: The Function for the Environment.

        Keyword Args:
            promote: Move ``live`` to the new Version.
            expect_live: Refuse if ``live`` is not this Version.
            steps: Traffic percentages for a gradual Promote; instant if empty.
            interval: Seconds between Steps.

        Returns:
            What happened.

        Raises:
            ConflictError: If ``expect_live`` does not match, or ``live`` changed
                since the read this command is acting on.
            ReleaseError: If a Secret parameter is missing, the Function or its
                ``live`` Alias is missing, ``steps`` is invalid, a gradual Promote
                has a negative or non-finite ``interval`` or no CloudWatch gateway,
                or it was stopped.
            PreflightError: If Preflight or the alarm check finds errors.

        """
        name = spec.function_name
        problems: list[str] = []
        if promote:
            self._check_steps(steps)
            self._check_interval(steps, interval)
            problems = self._alarm_problems(name, steps, interval)
        self._run_preflight(spec, problems)
        if self._pinner is not None:
            spec = self._pinner.pin(spec)
        try:
            previous = self._gw.get_alias(name, LIVE)
        except LookupError as exc:
            raise ReleaseError(str(exc)) from exc
        if expect_live is not None and previous.version != expect_live:
            msg = f"{name}: live is {previous.version}, expected {expect_live}"
            raise ConflictError(msg)
        self._say(f"{name}: update code -> {spec.image}")
        self._gw.update_code(name, spec.image)
        self._gw.wait_updated(name)
        self._configure(spec)
        version = self._gw.publish_version(name, spec.description)
        self._gw.wait_version_active(name, version)
        self._say(f"{name}: published version {version}")
        if promote:
            self.promote(
                name,
                version,
                steps=steps,
                interval=interval,
                published=True,
                alias=previous,
            )
        return ReleaseResult(name, version, previous.version, promoted=promote)

    def _configure(self, spec: FunctionSpec) -> None:
        """
        Update ``$LATEST``'s configuration, binding or unbinding its VPC if needed.

        The live binding is read after the image update, so the comparison is
        against what the Function has now.

        Args:
            spec: The Function for the Environment.

        Raises:
            ReleaseError: If the Function is missing, or Lambda refuses or fails
                the update.

        """
        name = spec.function_name
        try:
            live = self._gw.get_live_configuration(name)
        except LookupError as exc:
            raise ReleaseError(str(exc)) from exc
        change = self._classifier.classify(spec.vpc, live)
        if change.kind:
            self._say(f"{name}: {change.kind} vpc")
        self._say(f"{name}: update configuration")
        self._gw.update_configuration(spec, send_vpc=change.send)
        self._gw.wait_updated(name, vpc_change=change.send)

    def _run_preflight(self, spec: FunctionSpec, extra: Sequence[str] = ()) -> None:
        """
        Stop the Release if Preflight reports any error.

        Args:
            spec: The Function for the Environment.
            extra: Problems found elsewhere, such as by the alarm check; they are
                listed after the checks' own, in the same message.

        Raises:
            PreflightError: Listing every error together (exit code 2, like plan).

        """
        if self._preflight is None and not extra:
            return
        errors = []
        if self._preflight is not None:
            errors = [
                p.message for p in self._preflight.run(spec) if p.level == "error"
            ]
        errors.extend(extra)
        if errors:
            raise PreflightError(self._preflight_text(spec.function_name, errors))

    def _preflight_text(self, function_name: str, problems: Sequence[str]) -> str:
        """
        Build the one-line ``preflight failed`` message, with secrets redacted.

        Args:
            function_name: The Lambda function name.
            problems: Every problem found, in order.

        Returns:
            ``{function_name}: preflight failed: `` and the problems joined by
            a semicolon and a space.

        """
        return self._redact(
            f"{function_name}: preflight failed: " + "; ".join(problems)
        )

    @staticmethod
    def _check_steps(steps: list[int] | None) -> None:
        """
        Refuse Steps that do not increase or do not end at 100.

        Args:
            steps: The traffic percentages, or ``None`` for an instant Promote.

        Raises:
            ReleaseError: If ``steps`` is given and is not valid.

        """
        if not steps:
            return
        if steps != sorted(set(steps)) or steps[-1] != 100 or steps[0] <= 0:  # noqa: PLR2004
            msg = "steps must increase and end at 100, e.g. 10,50,100"
            raise ReleaseError(msg)

    @classmethod
    def _check_interval(cls, steps: list[int] | None, interval: float) -> None:
        """
        Refuse a gradual Promote whose interval is not a usable wait.

        Args:
            steps: The traffic percentages, or ``None`` for an instant Promote.
            interval: Seconds between Steps; not looked at for an instant Promote.

        Raises:
            ReleaseError: If the Promote is gradual and ``interval`` is not a
                finite number of zero or more.

        """
        if cls._is_gradual(steps) and not (math.isfinite(interval) and interval >= 0):
            msg = "interval must be a finite number of seconds, zero or more"
            raise ReleaseError(msg)

    @staticmethod
    def _is_gradual(steps: list[int] | None) -> bool:
        """
        Say whether the Steps include a partial one.

        Args:
            steps: The traffic percentages, or ``None`` for an instant Promote.

        Returns:
            ``True`` when there is more than one percentage; ``--steps 100`` is
            an instant Promote.

        """
        return steps is not None and len(steps) > 1

    def _alarm_problems(
        self, function_name: str, steps: list[int] | None, interval: float
    ) -> list[str]:
        """
        List what stops a gradual Promote from starting; nothing for an instant one.

        Args:
            function_name: The Lambda function name.
            steps: The traffic percentages, or ``None`` for an instant Promote.
            interval: Seconds between Steps.

        Returns:
            The problem texts; empty when the Promote is instant or the alarms
            are fine.

        Raises:
            ReleaseError: If the Promote is gradual and no CloudWatch gateway
                was given.

        """
        if not self._is_gradual(steps):
            return []
        return self._require_guard(function_name).preflight(function_name, interval)

    def _require_guard(self, function_name: str) -> AliasAlarmGuard:
        """
        Return the alarm guard a gradual Promote needs.

        Args:
            function_name: The Lambda function name.

        Returns:
            The guard built from the CloudWatch gateway.

        Raises:
            ReleaseError: If no CloudWatch gateway was given.

        """
        if self._guard is None:
            msg = (
                f"{function_name}: a gradual Promote needs a CloudWatch gateway "
                "to read the Alias alarms, and none was configured"
            )
            raise ReleaseError(msg)
        return self._guard

    def promote(  # noqa: PLR0913
        self,
        function_name: str,
        version: str,
        *,
        steps: list[int] | None = None,
        interval: float = 300,
        published: bool = False,
        alias: AliasState | None = None,
    ) -> None:
        """
        Move ``live`` to ``version``.

        Args:
            function_name: The Lambda function name.
            version: The target Version.

        Keyword Args:
            steps: Percentages of traffic sent to ``version``, ending in 100.
            interval: Seconds between Steps.
            published: ``True`` when a Release just published ``version``, so a
                refusal says the Version exists.
            alias: The deciding read. When passed, its Version is the prior and
                its revision is what the first alias write sends; ``live`` is not
                read again.

        Raises:
            ReleaseError: If ``steps`` is not increasing and ending in 100, a
                gradual Promote has a negative or non-finite ``interval`` or no
                CloudWatch gateway, or it was stopped and ``live`` was Demoted.
            PreflightError: If the alarm check refuses a gradual Promote.
            PromoteStoppedError: If an alarm stopped the Promote, or the Demote
                failed.
            ConflictError: If ``live`` changed since the deciding read, so it was
                not updated.

        """
        self._check_steps(steps)
        self._check_interval(steps, interval)
        state = alias if alias is not None else self._gw.get_alias(function_name, LIVE)
        if state.version == version:
            self._say(f"{function_name}: live already {version}")
            return
        if not steps or not self._is_gradual(steps):
            self._gw.set_alias(function_name, LIVE, version, revision=state.revision)
            self._record_live(function_name, state.arn, version, at=self._clock())
            self._say(f"{function_name}: live -> {version}")
            return
        problems = self._alarm_problems(function_name, steps, interval)
        if problems:
            if published:
                problems.append(
                    f"version {version} was published, but live did not move"
                )
            raise PreflightError(self._preflight_text(function_name, problems))
        GradualPromote(
            self._gw,
            self._require_guard(function_name),
            function_name=function_name,
            version=version,
            prior=state.version,
            steps=steps,
            interval=interval,
            say=self._say,
            sleep=self._sleep,
            revision=state.revision,
            recorder=self._recorder,
            clock=self._clock,
            alias_arn=state.arn,
        ).run()

    def demote(self, function_name: str, version: str | None = None) -> str:
        """
        Move ``live`` back.

        A named Version must not be later than the one ``live`` points at. While
        ``live`` is split, the target is that Version whether or not one was
        named, and the split is cleared. Otherwise a named Version is used, or
        the one just before ``live``. The write sends the revision from that read.

        Args:
            function_name: The Lambda function name.
            version: A specific earlier Version.

        Returns:
            The Version now live.

        Raises:
            ConflictError: If ``live`` changed since it was read, so it was not
                updated.
            ReleaseError: If there is no earlier Version, or the named Version is
                later than the one ``live`` points at.

        """
        state = self._gw.get_alias(function_name, LIVE)
        target = self._demote_target(function_name, state, version)
        self._gw.set_alias(function_name, LIVE, target, revision=state.revision)
        self._record_live(function_name, state.arn, target, at=self._clock())
        self._say(f"{function_name}: live -> {target}")
        return target

    def _record_live(
        self, function_name: str, alias_arn: str, version: str, *, at: datetime
    ) -> None:
        """
        Record a Live move that left ``live`` on one Version.

        Args:
            function_name: The Lambda function name.
            alias_arn: The Alias ARN from the deciding read.
            version: The Version ``live`` was left on.

        Keyword Args:
            at: The UTC time the Alias update returned.

        Side Effects:
            May write the Live-move tags on the Function.

        """
        self._recorder.record(function_name, alias_arn, version, at=at)

    def _demote_target(
        self,
        function_name: str,
        state: AliasState,
        version: str | None,
    ) -> str:
        """
        Choose the Version a Demote points ``live`` at.

        Args:
            function_name: The Lambda function name.
            state: The Alias as it is now.
            version: A named Version, or ``None`` for the default.

        Returns:
            The Version to make live.

        Raises:
            ReleaseError: If there is no earlier Version, or the named Version is
                later than the one ``live`` points at.

        """
        if version is not None and int(version) > int(state.version):
            msg = (
                f"{function_name}: version {version} is later than live {state.version}"
            )
            raise ReleaseError(msg)
        if state.routing:
            return state.version
        if version is not None:
            return version
        earlier = [
            v
            for v in self._gw.list_versions(function_name)
            if int(v) < int(state.version)
        ]
        if not earlier:
            msg = f"{function_name}: no version before {state.version}"
            raise ReleaseError(msg)
        return earlier[-1]
