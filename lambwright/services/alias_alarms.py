"""Read the alarms on the ``live`` Alias and turn them into Preflight problems."""

from __future__ import annotations

from typing import TYPE_CHECKING

from lambwright.exc import AlarmReadError
from lambwright.services.gateway import ALARM_ALIAS

if TYPE_CHECKING:
    from lambwright.services.gateway import AliasAlarm, CloudWatchGateway

#: The alarm state that stops a gradual Promote.
ALARM_STATE = "ALARM"


def format_number(value: float) -> str:
    """
    Print a number with no decimal point when it is whole.

    Args:
        value: The number to print.

    Returns:
        ``"300"`` for ``300`` and ``300.0``; ``"0.5"`` for ``0.5``.

    """
    number = float(value)
    return str(int(number)) if number.is_integer() else str(value)


class AliasAlarmGuard:
    """
    Read the alarms that guard a gradual Promote and judge them.

    Stateless: every call reads CloudWatch afresh through the gateway. The
    Preflight problem texts are the contract of ADR 0010, section "Messages".

    Args:
        gateway: Where the alarms on the ``live`` Alias are read from.

    """

    def __init__(self, gateway: CloudWatchGateway) -> None:
        """
        Keep the gateway.

        Args:
            gateway: Where the alarms on the ``live`` Alias are read from.

        """
        #: Where the alarms on the ``live`` Alias are read from.
        self._gateway = gateway

    def read(self, function_name: str) -> list[AliasAlarm]:
        """
        Read the alarms on the ``live`` Alias once.

        Args:
            function_name: The Lambda function name.

        Returns:
            The alarms, sorted by name; empty when there are none.

        Raises:
            AlarmReadError: If CloudWatch cannot be read.

        """
        return self._gateway.alias_alarms(function_name)

    @staticmethod
    def fired(alarms: list[AliasAlarm]) -> list[str]:
        """
        Name the alarms that are in ``ALARM``.

        Args:
            alarms: The alarms to look at.

        Returns:
            The names of the alarms in ``ALARM``, sorted.

        """
        return sorted(a.name for a in alarms if a.state == ALARM_STATE)

    def preflight(self, function_name: str, interval: float) -> list[str]:
        """
        List what stops a gradual Promote of this Function from starting.

        Args:
            function_name: The Lambda function name.
            interval: The seconds to wait at each Step.

        Returns:
            The problem texts, in the order of ADR 0010; empty when the alarms
            are fine. When the alarms cannot be read, that is the only problem.

        """
        try:
            alarms = self.read(function_name)
        except AlarmReadError as err:
            return [self._unreadable(err)]
        if not alarms:
            return [self._none_found(function_name)]
        problems = []
        in_alarm = self.fired(alarms)
        if in_alarm:
            problems.append(self._already_in_alarm(in_alarm))
        short = sorted((a for a in alarms if a.window > interval), key=lambda a: a.name)
        if short:
            problems.append(self._interval_too_short(short, interval))
        return problems

    @staticmethod
    def _none_found(function_name: str) -> str:
        """
        Build the problem for an Alias with no alarms.

        Args:
            function_name: The Lambda function name.

        Returns:
            The problem text.

        """
        return (
            f"no alarms found for alias {ALARM_ALIAS}, so a gradual Promote has "
            "no safety net (looked for AWS/Lambda Errors, Throttles and Duration "
            f"with FunctionName={function_name} and "
            f"Resource={function_name}:{ALARM_ALIAS})"
        )

    @staticmethod
    def _already_in_alarm(names: list[str]) -> str:
        """
        Build the problem for an Alias whose alarms already fired.

        Args:
            names: The sorted names of the alarms in ``ALARM``.

        Returns:
            The problem text.

        """
        return (
            f"alias {ALARM_ALIAS} is already in ALARM ({', '.join(names)}), "
            "so a gradual Promote will not start"
        )

    @staticmethod
    def _interval_too_short(short: list[AliasAlarm], interval: float) -> str:
        """
        Build the problem for alarms whose window is longer than the interval.

        Args:
            short: The alarms with a window longer than ``interval``, sorted by name.
            interval: The seconds to wait at each Step.

        Returns:
            The problem text.

        """
        clauses = ", ".join(
            f"alarm {a.name} ({format_number(a.period or 0)}s x "
            f"{format_number(a.evaluation_periods or 0)} = "
            f"{format_number(a.window)}s)"
            for a in short
        )
        minimum = format_number(max(a.window for a in short))
        return (
            f"--interval {format_number(interval)}s is shorter than the window "
            f"of {clauses}, so it cannot see a Step's traffic; "
            f"use --interval {minimum} or longer"
        )

    @staticmethod
    def _unreadable(err: AlarmReadError) -> str:
        """
        Build the problem for alarms that could not be read.

        Args:
            err: The error the gateway raised.

        Returns:
            The problem text.

        """
        return (
            f"cannot read the alarms for alias {ALARM_ALIAS} "
            f"({err.code}: {err.message}); "
            "needs cloudwatch:DescribeAlarmsForMetric"
        )
