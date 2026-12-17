"""Record a Live move on the Function, in two tags."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from lambwright.services.gateway import unqualified_function_arn

if TYPE_CHECKING:
    from collections.abc import Callable

    from lambwright.services.gateway import LambdaGateway

#: The Alias whose move is recorded.
LIVE = "live"

#: Tag whose value is the Version ARN, one space, and the UTC time.
LIVE_KEY = "lambwright:live"

#: Tag whose value is the caller ARN. Removed when the caller cannot be read.
ACTOR_KEY = "lambwright:actor"

#: ``lambwright:live`` is an ARN, one space, and ``YYYY-MM-DDTHH:MM:SSZ``.
_LIVE_VALUE = re.compile(
    r"(?P<arn>arn:\S+) (?P<at>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)\Z"
)


@dataclass(frozen=True)
class LiveMove:
    """The last time live was left on one Version, and who did it."""

    #: The qualified Version ARN live was left on.
    version_arn: str
    #: The UTC time the Alias update returned.
    at: datetime
    #: The caller ARN, or ``None`` when it was not recorded.
    actor: str | None


def utc_now() -> datetime:
    """
    Return the current time in UTC.

    Returns:
        An aware UTC time.

    """
    return datetime.now(timezone.utc)


def format_live_value(version_arn: str, at: datetime) -> str:
    """
    Format the ``lambwright:live`` tag value.

    Args:
        version_arn: The qualified Version ARN.
        at: The time the Alias update returned.

    Returns:
        ``version_arn``, one space, and ``YYYY-MM-DDTHH:MM:SSZ``.

    """
    moment = at.astimezone(timezone.utc) if at.tzinfo is not None else at
    return f"{version_arn} {moment.strftime('%Y-%m-%dT%H:%M:%SZ')}"


def parse_live_move(tags: dict[str, str]) -> LiveMove | None:
    """
    Read a Live move from a Function's tags.

    Args:
        tags: The Function's tags. Only ``lambwright:live`` and
            ``lambwright:actor`` are read.

    Returns:
        The record, or ``None`` when ``lambwright:live`` is missing or is not
        an ARN, one space, and a ``Z`` timestamp. A missing actor is ``None``.

    """
    raw = tags.get(LIVE_KEY)
    if raw is None:
        return None
    match = _LIVE_VALUE.fullmatch(raw)
    if match is None:
        return None
    try:
        at = datetime.fromisoformat(match.group("at"))
    except ValueError:
        return None
    if at.tzinfo is None:
        return None
    return LiveMove(match.group("arn"), at, tags.get(ACTOR_KEY) or None)


class LiveMoveRecorder:
    """
    Write the Live-move tags after live is left on one Version.

    The caller passes the time. This recorder does not read a clock, and the
    confirming Alias read is not kept as a revision.

    Args:
        gateway: Reads the Alias and the caller, and writes tags.
        say: Writes a progress line when the move is not recorded.

    """

    def __init__(self, gateway: LambdaGateway, say: Callable[[str], None]) -> None:
        """
        Keep the gateway and the progress line.

        Args:
            gateway: Reads the Alias and the caller, and writes tags.
            say: Writes a progress line when the move is not recorded.

        """
        #: Reads the Alias and the caller, and writes tags.
        self._gateway = gateway
        #: Writes a progress line when the move is not recorded.
        self._say = say

    def record(
        self,
        function_name: str,
        alias_arn: str,
        version: str,
        *,
        at: datetime,
    ) -> None:
        """
        Record that ``live`` was left on ``version``, when the confirm read agrees.

        Args:
            function_name: The Lambda function name.
            alias_arn: The Alias ARN from the deciding read. Empty records nothing.
            version: The Version the update left ``live`` on.

        Keyword Args:
            at: The UTC time the Alias update returned. Not read from a clock here.

        Side Effects:
            May set or remove the Live-move tags on the Function. A tag failure
            is said and is not raised.

        """
        if not alias_arn:
            self._say(f"{function_name}: live move not recorded; alias arn is empty")
            return
        state = self._gateway.get_alias(function_name, LIVE)
        if state.version != version or state.routing:
            self._say(f"{function_name}: live move not recorded; live changed")
            return
        function_arn = unqualified_function_arn(alias_arn)
        value = format_live_value(f"{function_arn}:{version}", at)
        actor = self._caller()
        if actor:
            self._tag(
                function_name,
                function_arn,
                {LIVE_KEY: value, ACTOR_KEY: actor},
            )
            return
        if not self._untag(function_name, function_arn):
            return
        self._tag(function_name, function_arn, {LIVE_KEY: value})

    def _caller(self) -> str | None:
        """
        Read the caller ARN, treating a failure as absent.

        Returns:
            The caller ARN, or ``None`` when it is missing or the read failed.

        """
        try:
            actor = self._gateway.caller_arn()
        except Exception:  # noqa: BLE001
            return None
        return actor or None

    def _tag(self, function_name: str, function_arn: str, tags: dict[str, str]) -> None:
        """
        Set Live-move tags, reporting a failure without raising it.

        Args:
            function_name: The Lambda function name.
            function_arn: The unqualified Function ARN.
            tags: The keys to set.

        Side Effects:
            Calls ``tag_keys``.

        """
        try:
            self._gateway.tag_keys(function_arn, tags)
        except Exception as exc:  # noqa: BLE001
            self._say(f"{function_name}: live move not recorded; {exc}")

    def _untag(self, function_name: str, function_arn: str) -> bool:
        """
        Remove the actor tag before ``lambwright:live`` is written.

        Args:
            function_name: The Lambda function name.
            function_arn: The unqualified Function ARN.

        Returns:
            ``True`` when the actor tag was removed. ``False`` when the call
            failed, in which case ``lambwright:live`` is left unchanged.

        Side Effects:
            Calls ``untag_keys``.

        """
        try:
            self._gateway.untag_keys(function_arn, [ACTOR_KEY])
        except Exception as exc:  # noqa: BLE001
            self._say(f"{function_name}: live move not recorded; {exc}")
            return False
        return True
