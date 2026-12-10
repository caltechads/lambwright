"""``ValidateService`` against in-memory gateways."""

from __future__ import annotations

import pytest

from lambwright.exc import StateAccessError
from lambwright.models.config import Config
from lambwright.services.env_files import EnvValues
from lambwright.services.gateway import AliasState
from lambwright.services.lookups import TerraformLookups
from lambwright.services.validate_service import ValidateService
from tests.fakes import FakeStateGateway, configured

ENVS = {"test": {"profile": "p", "region": "us-east-1"}}


def make(env=None, terraform=False, fn=None):
    raw = {
        "project": "app",
        "image": "reg/app:${version}",
        "environments": ENVS,
        "functions": {"a": {"environment": env or {}, **(fn or {})}},
    }
    if terraform:
        raw["terraform"] = {
            "statefile": "s3://bkt/tf.tfstate",
            "lookups": {"repo": "repo_url", "tok": "token"},
        }
    return Config.model_validate(configured(raw))


class ShellGateway:
    """Read-only Lambda fake; any mutating method would be an AttributeError."""

    def __init__(self, existing=(), aliases=("app-a-test",), extra=()):
        self.existing = set(existing)
        self.aliases = set(aliases)
        self.extra = list(extra)
        self.calls: list[tuple] = []

    def function_exists(self, name):
        self.calls.append(("exists", name))
        return name in self.existing

    def get_alias(self, name, alias):
        self.calls.append(("alias", name, alias))
        if name not in self.aliases:
            raise LookupError(name)
        return AliasState("1")

    def update_status(self, n):
        return "Successful"

    def list_function_names(self, prefix):
        self.calls.append(("list", prefix))
        return [n for n in [*self.existing, *self.extra] if n.startswith(prefix)]


def lookups(cfg):
    gw = FakeStateGateway(
        {
            "repo_url": {"value": "ecr/app"},
            "token": {"value": "s3cr3t-value", "sensitive": True},
        }
    )
    return TerraformLookups(cfg.terraform, gw), gw


def errors(problems):
    return [p for p in problems if p.level == "error"]


def test_unknown_environment_is_an_error():
    probs = ValidateService().check(make(), "nope", "1.0.0")
    assert len(errors(probs)) == 1
    assert "unknown environment" in probs[0].message


def test_unresolved_env_placeholder_is_an_error():
    cfg = make(env={"X": "${env.MISSING}"})
    probs = ValidateService().check(cfg, "test", "1.0.0", EnvValues({}, {}))
    assert any("env.MISSING" in p.message for p in errors(probs))
    env = EnvValues({"MISSING": "v"}, {})
    assert not errors(ValidateService().check(cfg, "test", "1.0.0", env))


def test_lookup_is_always_checked():
    cfg = make(env={"X": "${terraform.repo}", "Y": "${terraform.nope}"}, terraform=True)
    lk, gw = lookups(cfg)
    probs = ValidateService(lk).check(cfg, "test", "1.0.0")
    assert len(gw.calls) == 1
    assert any("nope" in p.message for p in errors(probs))
    ok = make(env={"X": "${terraform.repo}"}, terraform=True)
    lk, _ = lookups(ok)
    assert not errors(ValidateService(lk).check(ok, "test", "1.0.0"))


def test_no_terraform_placeholder_makes_no_s3_call():
    cfg = make(terraform=True)
    lk, gw = lookups(cfg)
    ValidateService(lk).check(cfg, "test", "1.0.0")
    assert gw.calls == []


class DeniedStateGateway:
    """A state gateway whose read always fails."""

    def __init__(self):
        self.calls = 0

    def read(self, bucket, key, profile, region):
        self.calls += 1
        raise StateAccessError("no_key_or_denied", "AccessDenied")


def test_unreadable_state_is_the_only_problem():
    cfg = make(env={"X": "${terraform.repo}", "Y": "${env.NOPE}"}, terraform=True)
    gw = DeniedStateGateway()
    service = ValidateService(TerraformLookups(cfg.terraform, gw))
    probs = service.check(cfg, "test", "1.0.0", EnvValues({}, {}))
    assert [p.level for p in probs] == ["error"]
    assert "terraform" in probs[0].message.lower() or "state" in probs[0].message
    assert gw.calls == 1


def test_unreadable_state_hides_an_invalid_function_name():
    cfg = make(env={"X": "${terraform.repo}"}, terraform=True)
    cfg.functions["bad name!"] = cfg.functions.pop("a")
    gw = DeniedStateGateway()
    probs = ValidateService(TerraformLookups(cfg.terraform, gw)).check(
        cfg, "test", "1.0.0"
    )
    assert len(probs) == 1
    assert "bad name" not in probs[0].message


def test_missing_output_is_the_only_problem():
    cfg = make(env={"X": "${terraform.nope}", "Y": "${env.NOPE}"}, terraform=True)
    lk, gw = lookups(cfg)
    probs = ValidateService(lk).check(cfg, "test", "1.0.0", EnvValues({}, {}))
    assert len(probs) == 1
    assert "nope" in probs[0].message
    assert "s3cr3t-value" not in probs[0].message
    assert len(gw.calls) == 1


def test_state_is_read_once_for_image_and_functions():
    cfg = make(env={"X": "${terraform.repo}", "Y": "${terraform.tok}"}, terraform=True)
    cfg.image = "${terraform.repo}:${version}"
    lk, gw = lookups(cfg)
    assert not errors(ValidateService(lk).check(cfg, "test", "1.0.0"))
    assert len(gw.calls) == 1


def test_placeholder_only_in_another_environments_override_makes_no_call():
    cfg = make(
        terraform=True,
        fn={
            "per_environment_overrides": {
                "prod": {"environment": {"X": "${terraform.repo}"}}
            }
        },
    )
    lk, gw = lookups(cfg)
    assert not errors(ValidateService(lk).check(cfg, "test", "1.0.0"))
    assert gw.calls == []


def test_placeholder_in_this_environments_override_reads_the_state():
    cfg = make(
        terraform=True,
        fn={
            "per_environment_overrides": {
                "test": {"environment": {"X": "${terraform.repo}"}}
            }
        },
    )
    lk, gw = lookups(cfg)
    assert not errors(ValidateService(lk).check(cfg, "test", "1.0.0"))
    assert len(gw.calls) == 1


def test_placeholder_without_terraform_block_is_an_ordinary_problem():
    cfg = make(env={"X": "${terraform.repo}", "Y": "${env.NOPE}"})
    probs = ValidateService().check(cfg, "test", "1.0.0", EnvValues({}, {}))
    assert any("no terraform block" in p.message for p in probs)


def test_missing_shell_is_an_error():
    gw = ShellGateway(existing=[])
    probs = ValidateService(gateway=gw).check(make(), "test", "1.0.0", shells=True)
    assert any("app-a-test" in p.message for p in errors(probs))


def test_missing_live_alias_is_an_error():
    gw = ShellGateway(existing=["app-a-test"], aliases=())
    probs = ValidateService(gateway=gw).check(make(), "test", "1.0.0", shells=True)
    assert any("live" in p.message for p in errors(probs))


def test_unlisted_live_function_is_a_warning_only():
    gw = ShellGateway(
        existing=["app-a-test"],
        extra=["app-old-test", "app-old-prod", "other-x-test"],
    )
    probs = ValidateService(gateway=gw).check(make(), "test", "1.0.0", shells=True)
    assert not errors(probs)
    assert [p.level for p in probs] == ["warning"]
    assert "app-old-test" in probs[0].message
    assert ("list", "app-") in gw.calls
    assert "app-old-prod" not in probs[0].message


def test_validate_makes_no_mutating_call():
    gw = ShellGateway(existing=["app-a-test"])
    ValidateService(gateway=gw).check(make(), "test", "1.0.0", shells=True)
    assert {c[0] for c in gw.calls} <= {"exists", "alias", "list"}


def test_shells_not_touched_without_flag():
    gw = ShellGateway()
    ValidateService(gateway=gw).check(make(), "test", "1.0.0")
    assert gw.calls == []


def test_sensitive_value_not_in_problems():
    cfg = make(
        env={"X": "${terraform.tok}", "N": "${terraform.missing}"}, terraform=True
    )
    lk, _ = lookups(cfg)
    probs = ValidateService(lk).check(cfg, "test", "1.0.0")
    assert errors(probs)
    assert all("s3cr3t-value" not in p.message for p in probs)


def test_validation_error_does_not_echo_values():
    from pydantic import ValidationError

    from lambwright.models.config import FunctionSpec
    from lambwright.services.validate_service import validation_locations

    with pytest.raises(ValidationError) as caught:
        FunctionSpec(
            name="a",
            function_name="app-a-test",
            image="r/app:1",
            command=["h"],
            description="d",
            memory="s3cr3t-value",  # type: ignore[arg-type]
            timeout=30,
            ephemeral_storage=512,
            environment={},
        )
    assert "s3cr3t-value" in str(caught.value)  # pydantic does echo it
    text = validation_locations(caught.value)
    assert "memory" in text
    assert "s3cr3t-value" not in text


def test_in_aws_warning_matches_project_prefix_and_environment_suffix():
    gw = ShellGateway(
        existing=["app-a-test"],
        extra=["app-other-test", "app-other-prod", "unrelated-a-test"],
    )
    probs = ValidateService(gateway=gw).check(make(), "test", "1.0.0", shells=True)
    assert [p.message for p in probs] == [
        "app-other-test is in AWS but not in the file"
    ]
