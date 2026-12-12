"""The CloudWatch gateway and the exceptions the Alias-alarm guard raises."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError, NoCredentialsError

from lambwright.exc import AlarmReadError, PromoteStoppedError, ReleaseError
from lambwright.services.gateway import AliasAlarm, BotocraftCloudWatchGateway


class StubAlarms:
    """Stands in for botocraft's ``MetricAlarm`` manager."""

    def __init__(self, by_metric=None, error=None):
        self.by_metric = by_metric or {}
        self.error = error
        #: Each call as ``(MetricName, Namespace, [(Name, Value), ...])``.
        self.calls = []

    def list_for_metric(self, MetricName, Namespace, *, Dimensions):  # noqa: N803
        self.calls.append(
            (MetricName, Namespace, [(d.Name, d.Value) for d in Dimensions])
        )
        if self.error is not None:
            raise self.error
        return self.by_metric.get(MetricName, [])


def metric_alarm(name, state="OK", period=60, periods=1):
    return SimpleNamespace(
        AlarmName=name, StateValue=state, Period=period, EvaluationPeriods=periods
    )


def gateway_with(stub):
    gw = BotocraftCloudWatchGateway("no-such-profile", "us-west-2")
    gw._alarms = stub
    return gw


def test_alias_alarms_asks_for_each_metric_with_exact_dimensions():
    stub = StubAlarms()

    gateway_with(stub).alias_alarms("p-hello-test")

    assert [c[0] for c in stub.calls] == ["Errors", "Throttles", "Duration"]
    assert {c[1] for c in stub.calls} == {"AWS/Lambda"}
    for call in stub.calls:
        assert call[2] == [
            ("FunctionName", "p-hello-test"),
            ("Resource", "p-hello-test:live"),
        ]


def test_alias_alarms_merges_by_name_and_maps_fields():
    stub = StubAlarms(
        {
            "Errors": [metric_alarm("zz-both", "ALARM", 300, 2)],
            "Duration": [
                metric_alarm("zz-both", "ALARM", 300, 2),
                metric_alarm("aa-slow", None, None, None),
            ],
        }
    )

    result = gateway_with(stub).alias_alarms("p-hello-test")

    assert result == [
        AliasAlarm("aa-slow", "INSUFFICIENT_DATA", None, None),
        AliasAlarm("zz-both", "ALARM", 300, 2),
    ]
    assert result[1].window == 600
    assert result[0].window == 0


def test_alias_alarms_returns_empty_when_none():
    assert gateway_with(StubAlarms()).alias_alarms("p-hello-test") == []


def test_botocore_error_becomes_alarm_read_error():
    exc = NoCredentialsError()
    gw = gateway_with(StubAlarms(error=exc))

    with pytest.raises(AlarmReadError) as caught:
        gw.alias_alarms("p-hello-test")

    assert caught.value.code == "NoCredentialsError"
    assert caught.value.message == str(exc)


def test_client_error_becomes_alarm_read_error():
    exc = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "nope"}},
        "DescribeAlarmsForMetric",
    )
    gw = gateway_with(StubAlarms(error=exc))

    with pytest.raises(AlarmReadError) as caught:
        gw.alias_alarms("p-hello-test")

    assert caught.value.code == "AccessDenied"
    assert caught.value.message == "nope"


def test_construction_builds_no_session():
    gw = BotocraftCloudWatchGateway("no-such-profile", "us-west-2")

    assert gw._alarms is None


def test_alarm_read_error_str():
    exc = AlarmReadError("AccessDenied", "nope")

    assert str(exc) == "AccessDenied: nope"
    assert (exc.code, exc.message) == ("AccessDenied", "nope")


def test_promote_stopped_error_is_release_error_with_fields():
    exc = PromoteStoppedError(
        "stopped text",
        function="hello",
        cause="alarm",
        pct=25,
        new="7",
        prior="6",
        demote_failed=False,
    )

    assert isinstance(exc, ReleaseError)
    assert str(exc) == "stopped text"
    assert (exc.function, exc.cause, exc.pct) == ("hello", "alarm", 25)
    assert (exc.new, exc.prior, exc.demote_failed) == ("7", "6", False)
