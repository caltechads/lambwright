"""Tests for ``AliasAlarmGuard`` and its Preflight problem texts."""

from __future__ import annotations

import pytest

from lambwright.exc import AlarmReadError
from lambwright.services.alias_alarms import AliasAlarmGuard, format_number
from tests.fakes import FakeCloudWatchGateway, alarm

FN = "p-hello-test"


def _guard(*readings) -> AliasAlarmGuard:
    return AliasAlarmGuard(FakeCloudWatchGateway(*readings))


@pytest.mark.parametrize(
    ("value", "text"),
    [(300.0, "300"), (300, "300"), (0.5, "0.5"), (12.25, "12.25")],
)
def test_format_number(value, text):
    assert format_number(value) == text


def test_no_alarms_found():
    assert _guard([]).preflight(FN, 300) == [
        (
            "no alarms found for alias live, so a gradual Promote has no safety net "
            "(looked for AWS/Lambda Errors, Throttles and Duration with "
            "FunctionName=p-hello-test and Resource=p-hello-test:live)"
        ),
    ]


def test_already_in_alarm_names_sorted():
    alarms = [
        alarm("b-errors", "ALARM"),
        alarm("a-errors", "ALARM"),
    ]
    assert _guard(alarms).preflight(FN, 300) == [
        (
            "alias live is already in ALARM (a-errors, b-errors), "
            "so a gradual Promote will not start"
        ),
    ]


def test_ok_and_insufficient_data_are_clean():
    alarms = [
        alarm("a-errors", "OK", 60, 1),
        alarm("b-errors", "INSUFFICIENT_DATA", 60, 1),
    ]
    assert _guard(alarms).preflight(FN, 300) == []


def test_interval_shorter_than_window():
    assert _guard([alarm("x-errors", "OK", 60, 3)]).preflight(FN, 60) == [
        (
            "--interval 60s is shorter than the window of alarm x-errors "
            "(60s x 3 = 180s), so it cannot see a Step's traffic; "
            "use --interval 180 or longer"
        ),
    ]


def test_interval_equal_to_window_is_allowed():
    assert _guard([alarm("x-errors", "OK", 60, 3)]).preflight(FN, 180) == []


def test_two_short_alarms_list_both_and_use_largest_window():
    alarms = [
        alarm("b-errors", "OK", 300, 1),
        alarm("a-errors", "OK", 60, 3),
    ]
    assert _guard(alarms).preflight(FN, 60) == [
        (
            "--interval 60s is shorter than the window of alarm a-errors "
            "(60s x 3 = 180s), alarm b-errors (300s x 1 = 300s), "
            "so it cannot see a Step's traffic; use --interval 300 or longer"
        ),
    ]


def test_interval_prints_whole_seconds():
    assert _guard([alarm("x-errors", "OK", 300, 3)]).preflight(FN, 300.0) == [
        (
            "--interval 300s is shorter than the window of alarm x-errors "
            "(300s x 3 = 900s), so it cannot see a Step's traffic; "
            "use --interval 900 or longer"
        ),
    ]


def test_fractional_interval_keeps_decimals():
    assert _guard([alarm("x-errors", "OK", 60, 1)]).preflight(FN, 0.5) == [
        (
            "--interval 0.5s is shorter than the window of alarm x-errors "
            "(60s x 1 = 60s), so it cannot see a Step's traffic; "
            "use --interval 60 or longer"
        ),
    ]


def test_missing_period_counts_as_zero_window():
    alarms = [alarm("x-errors", "OK", None, None), alarm("y-errors", "OK", None, 3)]
    assert _guard(alarms).preflight(FN, 1) == []


def test_all_problems_reported_together():
    alarms = [alarm("x-errors", "ALARM", 300, 3)]
    assert _guard(alarms).preflight(FN, 60) == [
        (
            "alias live is already in ALARM (x-errors), "
            "so a gradual Promote will not start"
        ),
        (
            "--interval 60s is shorter than the window of alarm x-errors "
            "(300s x 3 = 900s), so it cannot see a Step's traffic; "
            "use --interval 900 or longer"
        ),
    ]


def test_unreadable_is_the_only_problem():
    guard = _guard(AlarmReadError("AccessDenied", "no"))
    assert guard.preflight(FN, 60) == [
        (
            "cannot read the alarms for alias live (AccessDenied: no); "
            "needs cloudwatch:DescribeAlarmsForMetric"
        ),
    ]


def test_preflight_reads_with_the_plain_function_name():
    gateway = FakeCloudWatchGateway([])
    AliasAlarmGuard(gateway).preflight(FN, 60)
    assert gateway.calls == [FN]


def test_read_returns_the_alarms():
    alarms = [alarm("a-errors")]
    assert _guard(alarms).read(FN) == alarms


def test_read_lets_alarm_read_error_through():
    with pytest.raises(AlarmReadError) as caught:
        _guard(AlarmReadError("Throttling", "slow")).read(FN)
    assert caught.value.code == "Throttling"


def test_fired_sorted():
    alarms = [
        alarm("c-errors", "OK"),
        alarm("b-errors", "ALARM"),
        alarm("a-errors", "ALARM"),
        alarm("d-errors", "INSUFFICIENT_DATA"),
    ]
    assert AliasAlarmGuard.fired(alarms) == ["a-errors", "b-errors"]
    assert AliasAlarmGuard.fired([]) == []
