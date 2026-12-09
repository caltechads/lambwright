"""``PlanService``: what Release would change, read-only."""

from __future__ import annotations

import boto3
import pytest
from botocore.stub import Stubber

from lambwright.models.config import FunctionSpec
from lambwright.services.gateway import BotocraftGateway, LiveConfiguration
from lambwright.services.lookups import LookupValues, Output
from lambwright.services.plan_service import PlanService
from lambwright.services.preflight import Preflight, ShellExists
from lambwright.services.validate_service import Problem

SPEC = FunctionSpec(
    name="h",
    function_name="p-test-h",
    image="r/p:1.0.0",
    command=["p.functions.h.handler"],
    description="d",
    memory=256,
    timeout=30,
    ephemeral_storage=512,
    environment={"A": "1"},
)

LIVE = LiveConfiguration(
    version="$LATEST",
    image_uri="r/p:1.0.0",
    command=["p.functions.h.handler"],
    memory=256,
    timeout=30,
    ephemeral_storage=512,
    environment={"A": "1"},
)


class ReadOnlyGateway:
    """Answers reads; any other attribute (a write) fails the test."""

    def __init__(self, live: LiveConfiguration | None = LIVE) -> None:
        self.live = live
        self.reads: list[str] = []

    def function_exists(self, name):
        self.reads.append("exists")
        return self.live is not None

    def get_live_configuration(self, name):
        self.reads.append("live")
        if self.live is None:
            raise LookupError(name)
        return self.live

    def __getattr__(self, name):
        def fail(*args, **kwargs):
            msg = f"unexpected call to {name}"
            raise AssertionError(msg)

        return fail


class FixedCheck:
    def __init__(self, problems):
        self.problems = problems

    def check(self, spec):
        return self.problems


def service(gw, checks=(), **kwargs):
    return PlanService(gw, Preflight(list(checks)), **kwargs)


def live(**changes):
    return LiveConfiguration(**{**LIVE.__dict__, **changes})


def test_plan_reports_only_changed_fields():
    gw = ReadOnlyGateway(
        live(memory=128, command=["old"], environment={"A": "1", "B": "2"})
    )
    result = service(gw).plan([SPEC])
    got = {(c.function, c.field, c.old, c.new) for c in result.changes}
    assert got == {
        ("p-test-h", "memory", "128", "256"),
        ("p-test-h", "command", "['old']", "['p.functions.h.handler']"),
        ("p-test-h", "environment.B", "***", "<unset>"),
    }


def test_plan_reports_image_and_timeout_and_storage():
    gw = ReadOnlyGateway(live(image_uri="r/p:0.9", timeout=3, ephemeral_storage=1024))
    fields = {c.field for c in service(gw).plan([SPEC]).changes}
    assert fields == {"image", "timeout", "ephemeral_storage"}


def test_plan_with_no_changes_says_so():
    result = service(ReadOnlyGateway()).plan([SPEC])
    assert result.changes == []
    assert result.problems == []
    assert not result.failed


def test_plan_includes_preflight_problems():
    check = FixedCheck([Problem("error", "boom"), Problem("warning", "hmm")])
    result = service(ReadOnlyGateway(), [check]).plan([SPEC])
    assert [(p.level, p.message) for p in result.problems] == [
        ("error", "boom"),
        ("warning", "hmm"),
    ]
    assert result.failed


def test_missing_shell_does_not_crash():
    gw = ReadOnlyGateway(None)
    result = service(gw, [ShellExists(gw)]).plan([SPEC])
    assert result.changes == []
    assert result.failed
    assert "p-test-h" in result.problems[0].message


def test_plan_makes_no_write_call():
    gw = ReadOnlyGateway(live(memory=1))
    service(gw, [ShellExists(gw)]).plan([SPEC])  # any write raises AssertionError
    assert set(gw.reads) <= {"exists", "live"}


def test_plan_redacts_sensitive_lookup_value():
    values = LookupValues(
        declared={"tok": "token"},
        outputs={"token": Output("s3cr3t-value", sensitive=True)},
    )
    spec = SPEC.model_copy(
        update={"environment": {"A": "s3cr3t-value", "B": "new-s3cr3t-value"}}
    )
    gw = ReadOnlyGateway(live(environment={"A": "old", "B": "s3cr3t-value"}))
    check = FixedCheck([Problem("error", "bad s3cr3t-value")])
    result = service(gw, [check], redact=values.redact).plan([spec])
    text = repr(result)
    assert "s3cr3t-value" not in text
    assert "***" in text


@pytest.fixture
def real_gw():
    session = boto3.Session(
        aws_access_key_id="x",
        aws_secret_access_key="x",  # noqa: S106
        region_name="us-west-2",
    )
    from botocraft.services.lambda_ import LambdaAlias, LambdaFunction

    g = BotocraftGateway.__new__(BotocraftGateway)
    g._fns = LambdaFunction.objects.using(session)
    g._aliases = LambdaAlias.objects.using(session)
    return g


def test_get_live_configuration_reads_owned_fields(real_gw):
    with Stubber(real_gw._fns.client) as stub:
        stub.add_response(
            "get_function_configuration",
            {
                "FunctionName": "p-test-h",
                "Version": "$LATEST",
                "MemorySize": 256,
                "Timeout": 30,
                "EphemeralStorage": {"Size": 1024},
                "Environment": {"Variables": {"A": "1"}},
                "ImageConfigResponse": {"ImageConfig": {"Command": ["x.handler"]}},
            },
            {"FunctionName": "p-test-h"},
        )
        got = real_gw.get_live_configuration("p-test-h")
        stub.assert_no_pending_responses()
    assert got.memory == 256
    assert got.timeout == 30
    assert got.ephemeral_storage == 1024
    assert got.environment == {"A": "1"}
    assert got.command == ["x.handler"]
    assert got.version == "$LATEST"


def test_get_live_configuration_defaults_when_absent(real_gw):
    with Stubber(real_gw._fns.client) as stub:
        stub.add_response(
            "get_function_configuration",
            {"FunctionName": "p-test-h", "Version": "$LATEST"},
            {"FunctionName": "p-test-h"},
        )
        got = real_gw.get_live_configuration("p-test-h")
    assert got.command == []
    assert got.environment == {}
    assert got.ephemeral_storage == 512


def test_unreadable_live_image_is_reported_not_silently_skipped():
    result = service(ReadOnlyGateway(live(image_uri=None))).plan([SPEC])
    assert result.changes == []
    assert result.notes == [
        "p-test-h image: not compared (live image not readable via botocraft); "
        "will release r/p:1.0.0"
    ]


def test_known_live_image_adds_no_note():
    assert service(ReadOnlyGateway()).plan([SPEC]).notes == []


def test_environment_changes_show_key_and_kind_only():
    spec = SPEC.model_copy(
        update={"environment": {"A": "new-sentinel", "C": "c-sentinel"}}
    )
    gw = ReadOnlyGateway(live(environment={"A": "old-sentinel", "B": "b-sentinel"}))
    result = service(gw).plan([spec])
    kinds = {c.field: c.kind for c in result.changes}
    assert kinds == {
        "environment.A": "changed",
        "environment.B": "removed",
        "environment.C": "added",
    }
    assert "sentinel" not in repr(result.changes)


def test_unpinned_ssm_reference_equals_its_live_pin():
    spec = SPEC.model_copy(update={"environment": {"A": "1", "S": "ssm:/p"}})
    gw = ReadOnlyGateway(live(environment={"A": "1", "S": "ssm:/p:3"}))
    assert service(gw).plan([spec]).changes == []


@pytest.mark.parametrize(
    ("new", "old"),
    [
        ({"S": "ssm:/p"}, {"S": "ssm:/other:3"}),
        ({"S": "ssm:/p"}, {"S": "plain"}),
        ({"S": "ssm:/p:4"}, {"S": "ssm:/p:3"}),
        ({"S": "x"}, {"S": "y"}),
    ],
)
def test_other_environment_differences_are_still_changes(new, old):
    spec = SPEC.model_copy(update={"environment": new})
    gw = ReadOnlyGateway(live(environment=old))
    kinds = {c.field: c.kind for c in service(gw).plan([spec]).changes}
    assert kinds == {"environment.S": "changed"}
