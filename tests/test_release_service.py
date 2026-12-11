"""Release, Promote and Demote against an in-memory gateway."""

from __future__ import annotations

import pytest

from lambwright.exc import (
    ConfigurationError,
    ConflictError,
    PreflightError,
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
from tests.fakes import configured


class FakeGateway:
    """Records calls; Versions 1 and 2 exist, live is 2."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.versions = ["1", "2"]
        self.alias = AliasState("2")
        #: What ``get_environment`` returns: the live Version's variables.
        self.live_environment: dict[str, str] = {}
        #: What ``get_live_configuration`` returns; tests replace it.
        self.live = LiveConfiguration(
            version="$LATEST",
            image_uri=None,
            command=[],
            memory=256,
            timeout=30,
            ephemeral_storage=512,
            environment={},
        )

    def get_live_configuration(self, n):
        return self.live

    def get_environment(self, n, a):
        return dict(self.live_environment)

    def update_code(self, n, image):
        self.calls.append(("code", image))

    def update_configuration(self, spec, *, send_vpc):
        self.calls.append(("config", spec.memory, send_vpc))

    def wait_updated(self, n, *, vpc_change=False):
        self.calls.append(("wait", vpc_change))

    def publish_version(self, n, d):
        self.versions.append(str(len(self.versions) + 1))
        self.calls.append(("publish", self.versions[-1]))
        return self.versions[-1]

    def wait_version_active(self, n, v):
        self.calls.append(("active", v))

    def get_alias(self, n, a):
        return self.alias

    def set_alias(self, n, a, v, routing=None):
        self.calls.append(("alias", v, routing))
        self.alias = AliasState(v, routing or {})

    def list_versions(self, n):
        return self.versions

    def function_exists(self, n):
        return True

    def list_function_names(self, prefix):
        return []

    def update_status(self, n):
        return "Successful"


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


def pre_svc(gw, *, exists=True, present=True, status="Successful"):
    gw.exists = exists
    gw.status = status
    gw.function_exists = lambda n: gw.exists
    gw.update_status = lambda n: gw.status
    checks = [ShellExists(gw), ImageTagExists(_Ecr(present)), NoReleaseInProgress(gw)]
    return ReleaseService(gw, preflight=Preflight(checks), sleep=lambda _: None)


def test_missing_shell_blocks_release_before_any_lambda_write():
    gw = FakeGateway()
    with pytest.raises(PreflightError, match="p-hello-test"):
        pre_svc(gw, exists=False).release(SPEC)
    assert gw.calls == []


def test_missing_image_tag_blocks_release():
    gw = FakeGateway()
    with pytest.raises(PreflightError, match="r/p:1.0.0"):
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


def test_gradual_promote_shifts_then_clears_routing():
    gw = FakeGateway()
    svc(gw).promote("p-hello-test", "3", steps=[10, 50, 100])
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
    assert p.memory == 512 and t.memory == 256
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
    from tests.fakes import FakeParameterGateway, configured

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
