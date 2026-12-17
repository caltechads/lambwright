"""Release, Promote and Demote against an in-memory gateway."""

from __future__ import annotations

import pytest

from lambwright.exc import (
    AlarmReadError,
    ConfigurationError,
    ConflictError,
    PreflightError,
    PromoteStoppedError,
    ReleaseError,
)
from lambwright.models.config import Config, FunctionSpec
from lambwright.models.vpc import VpcSpec
from lambwright.services.config_loader import resolve
from lambwright.services.env_files import EnvValues
from lambwright.services.gateway import AliasState, LiveConfiguration
from lambwright.services.preflight import (
    ImageTagExists,
    NoReleaseInProgress,
    Preflight,
    ShellExists,
)
from lambwright.services.release_service import ReleaseService
from tests.fakes import FakeCloudWatchGateway, FakeGateway, alarm, configured

SPEC = FunctionSpec(
    name="hello",
    function_name="p-hello-test",
    image="r/p:1.0.0",
    command=["p.functions.hello.handler"],
    description="d",
    memory=256,
    timeout=30,
    ephemeral_storage=512,
    environment={},
)


def svc(gw):
    return ReleaseService(gw, sleep=lambda _: None)


def test_release_orders_steps_and_waits_between_updates():
    gw = FakeGateway()
    result = svc(gw).release(SPEC)
    kinds = [c[0] for c in gw.calls]
    assert kinds == ["code", "wait", "config", "wait", "publish", "active", "alias"]
    assert (result.version, result.previous, result.promoted) == ("3", "2", True)
    assert gw.alias.version == "3"


class _Ecr:
    def __init__(self, present=True):
        self.present = present

    def tag_exists(self, image):
        return self.present


def pre_svc(gw, *, exists=True, present=True, status="Successful", cloudwatch=None):
    gw.exists = exists
    gw.status = status
    gw.function_exists = lambda n: gw.exists
    gw.update_status = lambda n: gw.status
    checks = [ShellExists(gw), ImageTagExists(_Ecr(present)), NoReleaseInProgress(gw)]
    return ReleaseService(
        gw,
        preflight=Preflight(checks),
        sleep=lambda _: None,
        cloudwatch=cloudwatch,
    )


def test_missing_shell_blocks_release_before_any_lambda_write():
    gw = FakeGateway()
    with pytest.raises(PreflightError, match="p-hello-test"):
        pre_svc(gw, exists=False).release(SPEC)
    assert gw.calls == []


def test_missing_image_tag_blocks_release():
    gw = FakeGateway()
    with pytest.raises(PreflightError, match=r"r/p:1\.0\.0"):
        pre_svc(gw, present=False).release(SPEC)
    assert gw.calls == []


def test_in_progress_update_blocks_release():
    gw = FakeGateway()
    with pytest.raises(PreflightError, match="in progress"):
        pre_svc(gw, status="InProgress").release(SPEC)
    assert gw.calls == []


def test_all_errors_listed_together():
    gw = FakeGateway()
    service = pre_svc(gw, exists=False, present=False)
    with pytest.raises(PreflightError) as info:
        service.release(SPEC)
    assert "p-hello-test" in str(info.value)
    assert "r/p:1.0.0" in str(info.value)


def test_preflight_none_keeps_current_behavior():
    gw = FakeGateway()
    ReleaseService(gw, preflight=None, sleep=lambda _: None).release(SPEC)
    assert gw.calls[0] == ("code", "r/p:1.0.0")


def test_release_still_sends_the_tag_reference():
    gw = FakeGateway()
    pre_svc(gw).release(SPEC)
    assert gw.calls[0] == ("code", "r/p:1.0.0")


def test_no_promote_leaves_live():
    gw = FakeGateway()
    svc(gw).release(SPEC, promote=False)
    assert gw.alias.version == "2"


def test_expect_live_mismatch_writes_nothing():
    gw = FakeGateway()
    with pytest.raises(ConflictError):
        svc(gw).release(SPEC, expect_live="1")
    assert gw.calls == []
    assert gw.revisions == []


def test_release_promote_sends_the_revision_from_before_the_image_update():
    gw = FakeGateway()
    gw.alias = AliasState("2", revision="r-before")
    real = gw.get_alias

    def get_alias(name, alias):
        state = real(name, alias)
        gw.alias = AliasState(
            state.version,
            dict(state.routing),
            revision="r-during",
            arn=state.arn,
        )
        if gw.get_count == 1:
            return state
        return gw.alias

    gw.get_alias = get_alias
    svc(gw).release(SPEC)
    assert gw.get_count == 1
    assert gw.revisions == ["r-before"]


def test_gradual_promote_shifts_then_clears_routing():
    gw = FakeGateway()
    cloudwatch = FakeCloudWatchGateway([alarm()])
    service = ReleaseService(gw, sleep=lambda _: None, cloudwatch=cloudwatch)
    service.promote("p-hello-test", "3", steps=[10, 50, 100], interval=300)
    assert gw.calls == [
        ("alias", "2", {"3": 0.1}),
        ("alias", "2", {"3": 0.5}),
        ("alias", "3", None),
    ]


@pytest.mark.parametrize("steps", [[50, 10, 100], [10, 50], [0, 100]])
def test_bad_steps_rejected(steps):
    with pytest.raises(ReleaseError):
        svc(FakeGateway()).promote("f", "3", steps=steps)


def test_demote_goes_to_previous_and_stops_at_first():
    gw = FakeGateway()
    assert svc(gw).demote("f") == "1"
    with pytest.raises(ReleaseError):
        svc(gw).demote("f")


def test_demote_refuses_a_later_version():
    gw = FakeGateway()
    with pytest.raises(ReleaseError, match="version 3 is later than live 2"):
        svc(gw).demote("f", "3")
    assert gw.calls == []


def test_demote_sends_the_revision_it_read():
    gw = FakeGateway()
    gw.versions = ["1", "2", "3"]
    gw.alias = AliasState("2", {"3": 0.4}, revision="r-split")
    assert svc(gw).demote("f") == "2"
    assert gw.revisions == ["r-split"]
    assert gw.calls == [("alias", "2", None)]


def test_demote_during_a_split_returns_to_the_primary():
    gw = FakeGateway()
    gw.versions = ["1", "2", "3"]
    gw.alias = AliasState("2", {"3": 0.4})
    assert svc(gw).demote("f") == "2"
    assert gw.calls == [("alias", "2", None)]
    assert gw.alias == AliasState("2")


def test_named_demote_during_a_split_returns_to_the_primary():
    gw = FakeGateway()
    gw.versions = ["1", "2", "3"]
    gw.alias = AliasState("2", {"3": 0.4})
    assert svc(gw).demote("f", "1") == "2"
    assert gw.alias == AliasState("2")
    assert gw.calls == [("alias", "2", None)]


def test_demote_refuses_a_later_version_during_a_split():
    gw = FakeGateway()
    gw.alias = AliasState("2", {"3": 0.4})
    with pytest.raises(ReleaseError, match="version 4 is later than live 2"):
        svc(gw).demote("f", "4")
    assert gw.calls == []
    assert gw.alias == AliasState("2", {"3": 0.4})


def test_resolve_fills_placeholders_and_overrides():
    cfg = Config.model_validate(
        configured(
            {
                "project": "p",
                "image": "r/p:${version}",
                "environments": {"test": {"profile": "x"}, "prod": {"profile": "y"}},
                "functions": {
                    "hello": {
                        "handler": "p.functions.hello.handler",
                        "environment": {"E": "${environment}", "T": "${env.TOKEN}"},
                        "per_environment_overrides": {"prod": {"memory": 512}},
                    }
                },
            }
        )
    )
    (t,) = resolve(cfg, "test", "1.2.3", env=EnvValues({"TOKEN": "s"}, {}))
    assert t.image == "r/p:1.2.3"
    assert t.environment == {"E": "test", "T": "s"}
    assert t.command == ["p.functions.hello.handler"]
    with pytest.raises(ConfigurationError):  # prod has no TOKEN in the Env file
        resolve(cfg, "prod", "1.2.3")
    (p,) = resolve(cfg, "prod", "1.2.3", env=EnvValues({"TOKEN": "s"}, {}))
    assert p.memory == 512
    assert t.memory == 256
    with pytest.raises(ConfigurationError):
        resolve(cfg, "test", "1.2.3", env=EnvValues({"TOKEN": "s"}, {}), only=["nope"])


class _Ordered(FakeGateway):
    """FakeGateway that records every call, reads and writes, in ``events``."""

    def __init__(self, events):
        super().__init__()
        self.events = events

    def __getattribute__(self, attr):
        value = super().__getattribute__(attr)
        if attr.startswith("_") or not callable(value) or attr == "events":
            return value
        events = super().__getattribute__("events")

        def wrapper(*args, **kwargs):
            events.append(attr)
            return value(*args, **kwargs)

        return wrapper


def _ordered_service(*, with_preflight):
    from lambwright.services.secret_pinner import SecretPinner
    from tests.fakes import FakeParameterGateway

    events: list[str] = []

    class Params(FakeParameterGateway):
        def get(self, name):
            events.append(f"param:{name}")
            return super().get(name)

    gw = _Ordered(events)
    preflight = None
    if with_preflight:
        checks = [ShellExists(gw), ImageTagExists(_Ecr(True)), NoReleaseInProgress(gw)]
        preflight = Preflight(checks)
    service = ReleaseService(
        gw, preflight=preflight, pinner=SecretPinner(Params()), sleep=lambda _: None
    )
    return service, events


def test_release_pins_before_any_mutating_lambda_call():
    service, events = _ordered_service(with_preflight=True)
    spec = SPEC.model_copy(update={"environment": {"X": "ssm:/p/test/missing"}})
    with pytest.raises(ReleaseError, match="/p/test/missing"):
        service.release(spec)
    # Preflight's read-only checks, then the failed lookup, and nothing after it.
    assert events == ["function_exists", "update_status", "param:/p/test/missing"]


def test_release_pins_before_get_alias_without_preflight():
    service, events = _ordered_service(with_preflight=False)
    spec = SPEC.model_copy(update={"environment": {"X": "ssm:/p/test/missing"}})
    with pytest.raises(ReleaseError, match="/p/test/missing"):
        service.release(spec)
    assert events == ["param:/p/test/missing"]


def test_release_sends_pinned_environment():
    from lambwright.services.secret_pinner import SecretPinner
    from tests.fakes import FakeParameterGateway

    params = FakeParameterGateway()
    params.put("/p/test/db", "v", "arn")
    sent: list[dict[str, str]] = []

    class Recording(FakeGateway):
        def update_configuration(self, spec, *, send_vpc):
            sent.append(dict(spec.environment))
            super().update_configuration(spec, send_vpc=send_vpc)

    spec = SPEC.model_copy(update={"environment": {"DB": "ssm:/p/test/db", "A": "b"}})
    ReleaseService(
        Recording(), pinner=SecretPinner(params), sleep=lambda _: None
    ).release(spec)
    assert sent == [{"DB": "ssm:/p/test/db:1", "A": "b"}]


BOUND = SPEC.model_copy(
    update={"vpc": VpcSpec(subnets=["subnet-1", "subnet-2"], security_groups=["sg-1"])}
)


def _live(subnets=(), groups=()):
    return LiveConfiguration(
        version="$LATEST",
        image_uri=None,
        command=[],
        memory=256,
        timeout=30,
        ephemeral_storage=512,
        environment={},
        subnets=list(subnets),
        security_groups=list(groups),
    )


@pytest.mark.parametrize(
    ("spec", "live", "kind", "send"),
    [
        (BOUND, _live(), "binding", True),
        (BOUND, _live(["subnet-9"], ["sg-1"]), "rebinding", True),
        (BOUND, _live(["subnet-2", "subnet-1"], ["sg-1"]), "", True),
        (SPEC, _live(["subnet-1"], ["sg-1"]), "unbinding", True),
        (SPEC, _live(), "", False),
    ],
    ids=["binding", "rebinding", "unchanged", "unbinding", "never-bound"],
)
def test_release_sends_and_reports_the_binding(spec, live, kind, send):
    gw = FakeGateway()
    gw.live = live
    lines: list[str] = []
    ReleaseService(gw, progress=lines.append, sleep=lambda _: None).release(spec)
    assert [c for c in gw.calls if c[0] == "config"] == [("config", 256, send)]
    assert [c for c in gw.calls if c[0] == "wait"] == [
        ("wait", False),
        ("wait", send),
    ]
    reported = [line for line in lines if line.endswith(" vpc")]
    assert reported == ([f"p-hello-test: {kind} vpc"] if kind else [])


def test_unbound_function_never_receives_vpc_config():
    gw = FakeGateway()
    svc(gw).release(SPEC)
    assert ("config", 256, False) in gw.calls


def test_release_stops_before_publish_when_binding_fails():
    class Refusing(FakeGateway):
        def update_configuration(self, spec, *, send_vpc):
            raise ReleaseError("p-hello-test: vpc update failed: x")

    gw = Refusing()
    with pytest.raises(ReleaseError, match="vpc update failed"):
        svc(gw).release(BOUND)
    assert "publish" not in [c[0] for c in gw.calls]


def test_release_stops_before_publish_when_the_binding_wait_fails():
    class Failing(FakeGateway):
        def wait_updated(self, n, *, vpc_change=False):
            super().wait_updated(n, vpc_change=vpc_change)
            if vpc_change:
                raise ReleaseError("p-hello-test: vpc update failed: x")

    gw = Failing()
    with pytest.raises(ReleaseError, match="vpc update failed"):
        svc(gw).release(BOUND)
    assert "publish" not in [c[0] for c in gw.calls]


def test_release_reads_live_after_the_image_update():
    class Reading(FakeGateway):
        def get_live_configuration(self, n):
            self.calls.append(("live",))
            return super().get_live_configuration(n)

    gw = Reading()
    svc(gw).release(BOUND)
    kinds = [c[0] for c in gw.calls]
    assert kinds[:5] == ["code", "wait", "live", "config", "wait"]


def test_missing_function_on_the_live_read_is_a_release_error():
    class Missing(FakeGateway):
        def get_live_configuration(self, n):
            raise LookupError("function p-hello-test does not exist")

    with pytest.raises(ReleaseError, match="does not exist"):
        svc(Missing()).release(BOUND)


def test_pinned_release_keeps_the_binding():
    from lambwright.services.secret_pinner import SecretPinner
    from tests.fakes import FakeParameterGateway

    params = FakeParameterGateway()
    params.put("/p/test/db", "v", "arn")
    sent: list[VpcSpec | None] = []

    class Recording(FakeGateway):
        def update_configuration(self, spec, *, send_vpc):
            sent.append(spec.vpc)
            super().update_configuration(spec, send_vpc=send_vpc)

    spec = BOUND.model_copy(update={"environment": {"DB": "ssm:/p/test/db"}})
    ReleaseService(
        Recording(), pinner=SecretPinner(params), sleep=lambda _: None
    ).release(spec)
    assert sent == [BOUND.vpc]


def cw_svc(gw, cloudwatch):
    return ReleaseService(gw, sleep=lambda _: None, cloudwatch=cloudwatch)


def _unreadable():
    return FakeCloudWatchGateway(AlarmReadError("AccessDenied", "no"))


def test_instant_promote_makes_zero_cloudwatch_calls():
    gw = FakeGateway()
    cloudwatch = _unreadable()
    cw_svc(gw, cloudwatch).promote("p", "3")
    gw.alias = AliasState("2")
    cw_svc(gw, cloudwatch).promote("p", "3", steps=[100])
    assert cloudwatch.calls == []
    assert gw.alias.version == "3"


@pytest.mark.parametrize("interval", [float("nan"), float("inf"), -1])
def test_gradual_refuses_unusable_interval_before_anything_moves(interval):
    gw = FakeGateway()
    cloudwatch = FakeCloudWatchGateway([alarm()])
    expected = "interval must be a finite number of seconds, zero or more"
    with pytest.raises(ReleaseError, match=expected):
        cw_svc(gw, cloudwatch).promote("p", "3", steps=[10, 100], interval=interval)
    with pytest.raises(ReleaseError, match=expected):
        cw_svc(gw, cloudwatch).release(SPEC, steps=[10, 100], interval=interval)
    assert gw.calls == []
    assert cloudwatch.calls == []


def test_instant_promote_ignores_the_interval():
    gw = FakeGateway()
    cloudwatch = _unreadable()
    cw_svc(gw, cloudwatch).promote("p", "3", interval=float("nan"))
    gw.alias = AliasState("2")
    cw_svc(gw, cloudwatch).promote("p", "3", steps=[100], interval=-1)
    cw_svc(gw, cloudwatch).release(SPEC, interval=float("inf"))
    assert cloudwatch.calls == []


def test_release_no_promote_makes_zero_cloudwatch_calls():
    cloudwatch = _unreadable()
    cw_svc(FakeGateway(), cloudwatch).release(SPEC, steps=[10, 100], promote=False)
    assert cloudwatch.calls == []


def test_demote_makes_zero_cloudwatch_calls():
    cloudwatch = _unreadable()
    cw_svc(FakeGateway(), cloudwatch).demote("f")
    assert cloudwatch.calls == []


def test_promote_live_already_version_makes_no_cloudwatch_call():
    gw = FakeGateway()
    cloudwatch = _unreadable()
    cw_svc(gw, cloudwatch).promote("p", "2", steps=[10, 100])
    assert cloudwatch.calls == []
    assert gw.calls == []


def test_invalid_steps_rejected_before_alarm_preflight():
    gw = FakeGateway()
    cloudwatch = FakeCloudWatchGateway([alarm()])
    with pytest.raises(ReleaseError, match="steps must increase"):
        cw_svc(gw, cloudwatch).promote("p", "3", steps=[50, 10, 100])
    with pytest.raises(ReleaseError, match="steps must increase"):
        cw_svc(gw, cloudwatch).release(SPEC, steps=[50, 10, 100])
    assert cloudwatch.calls == []
    assert gw.calls == []


def test_promote_no_alarms_is_preflight_error():
    gw = FakeGateway()
    with pytest.raises(PreflightError) as info:
        cw_svc(gw, FakeCloudWatchGateway()).promote(
            "p-hello-test", "3", steps=[10, 100]
        )
    assert str(info.value).startswith("p-hello-test: preflight failed: no alarms found")
    assert [c for c in gw.calls if c[0] == "alias"] == []


def test_promote_alarm_already_firing_refused():
    gw = FakeGateway()
    cloudwatch = FakeCloudWatchGateway([alarm("x-errors", "ALARM")])
    with pytest.raises(PreflightError) as info:
        cw_svc(gw, cloudwatch).promote("p-hello-test", "3", steps=[10, 100])
    assert str(info.value) == (
        "p-hello-test: preflight failed: alias live is already in ALARM "
        "(x-errors), so a gradual Promote will not start"
    )
    assert gw.calls == []


def test_promote_interval_too_short_refused():
    gw = FakeGateway()
    cloudwatch = FakeCloudWatchGateway([alarm("x-errors", "OK", 180, 1)])
    with pytest.raises(PreflightError) as info:
        cw_svc(gw, cloudwatch).promote(
            "p-hello-test", "3", steps=[10, 100], interval=60
        )
    assert str(info.value) == (
        "p-hello-test: preflight failed: --interval 60s is shorter than the "
        "window of alarm x-errors (180s x 1 = 180s), so it cannot see a Step's "
        "traffic; use --interval 180 or longer"
    )
    assert gw.calls == []


def test_promote_unreadable_alarms_refused():
    gw = FakeGateway()
    with pytest.raises(PreflightError) as info:
        cw_svc(gw, _unreadable()).promote("p-hello-test", "3", steps=[10, 100])
    assert str(info.value) == (
        "p-hello-test: preflight failed: cannot read the alarms for alias live "
        "(AccessDenied: no); needs cloudwatch:DescribeAlarmsForMetric"
    )
    assert gw.calls == []


def test_gradual_without_cloudwatch_gateway_is_release_error():
    gw = FakeGateway()
    with pytest.raises(ReleaseError, match="CloudWatch"):
        svc(gw).promote("p-hello-test", "3", steps=[10, 100])
    with pytest.raises(ReleaseError, match="CloudWatch"):
        svc(gw).release(SPEC, steps=[10, 100])
    assert gw.calls == []


def test_release_steps_runs_alarm_preflight_before_any_write():
    gw = FakeGateway()
    with pytest.raises(PreflightError, match="no alarms found"):
        cw_svc(gw, FakeCloudWatchGateway()).release(SPEC, steps=[10, 100])
    assert gw.calls == []


def test_release_steps_refuses_short_interval_before_any_write():
    gw = FakeGateway()
    cloudwatch = FakeCloudWatchGateway([alarm("x-errors", "OK", 180, 1)])
    with pytest.raises(PreflightError, match=r"--interval 60s is shorter"):
        cw_svc(gw, cloudwatch).release(SPEC, steps=[10, 100], interval=60)
    assert gw.calls == []


def test_release_steps_merges_problems_into_one_line():
    gw = FakeGateway()
    service = pre_svc(gw, exists=False, cloudwatch=FakeCloudWatchGateway())
    with pytest.raises(PreflightError) as info:
        service.release(SPEC, steps=[10, 100])
    text = str(info.value)
    assert text.count("preflight failed:") == 1
    assert "\n" not in text
    assert text.index("does not exist") < text.index("no alarms found")
    assert "; no alarms found" in text
    assert gw.calls == []


def test_release_steps_checks_alarms_twice():
    gw = FakeGateway()
    cloudwatch = FakeCloudWatchGateway([alarm()], [alarm()], [alarm()])
    result = cw_svc(gw, cloudwatch).release(SPEC, steps=[10, 100])
    assert len(cloudwatch.calls) == 3
    assert gw.alias.version == "3"
    assert result.promoted


def test_post_publish_preflight_failure_says_version_published():
    gw = FakeGateway()
    cloudwatch = FakeCloudWatchGateway([alarm()], [alarm("x-errors", "ALARM")])
    with pytest.raises(PreflightError) as info:
        cw_svc(gw, cloudwatch).release(SPEC, steps=[10, 100])
    assert str(info.value).endswith("; version 3 was published, but live did not move")
    assert ("publish", "3") in gw.calls
    assert [c for c in gw.calls if c[0] == "alias"] == []


def test_release_steps_alarm_stop_raises_promote_stopped():
    gw = FakeGateway()
    cloudwatch = FakeCloudWatchGateway(
        [alarm()], [alarm()], [alarm("x-errors", "ALARM")]
    )
    with pytest.raises(PromoteStoppedError, match="alarm fired at 10%"):
        cw_svc(gw, cloudwatch).release(SPEC, steps=[10, 100])
    assert gw.alias.version == "2"
    assert gw.alias.routing == {}
