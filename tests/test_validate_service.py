"""``ValidateService`` against in-memory gateways."""

from __future__ import annotations

import pytest

from lambwright.models.config import Config
from lambwright.services.env_files import EnvValues
from lambwright.services.gateway import AliasState
from lambwright.services.lookups import TerraformLookups
from lambwright.services.validate_service import ValidateService
from tests.fakes import FakeStateGateway

ENVS = {"test": {"profile": "p", "region": "us-east-1"}}


def make(env=None, terraform=False, fn=None):
    raw = {
        "project": "app",
        "package": "app",
        "image": "reg/app:${version}",
        "environments": ENVS,
        "functions": {"a": {"environment": env or {}, **(fn or {})}},
    }
    if terraform:
        raw["terraform"] = {
            "statefile": "s3://bkt/tf.tfstate",
            "lookups": {"repo": "repo_url", "tok": "token"},
        }
    return Config.model_validate(raw)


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


def test_lookup_skipped_without_terraform_flag():
    cfg = make(env={"X": "${terraform.repo}"}, terraform=True)
    lk, gw = lookups(cfg)
    probs = ValidateService(lk).check(cfg, "test", "1.0.0")
    assert not errors(probs)
    assert gw.calls == []
    assert any("not checked" in p.message and "repo" in p.message for p in probs)


def test_lookup_checked_with_flag():
    cfg = make(env={"X": "${terraform.repo}", "Y": "${terraform.nope}"}, terraform=True)
    lk, gw = lookups(cfg)
    probs = ValidateService(lk).check(cfg, "test", "1.0.0", terraform=True)
    assert len(gw.calls) == 1
    assert any("nope" in p.message for p in errors(probs))
    ok = make(env={"X": "${terraform.repo}"}, terraform=True)
    lk, _ = lookups(ok)
    assert not errors(ValidateService(lk).check(ok, "test", "1.0.0", terraform=True))


def test_no_terraform_placeholder_makes_no_s3_call():
    cfg = make(terraform=True)
    lk, gw = lookups(cfg)
    ValidateService(lk).check(cfg, "test", "1.0.0", terraform=True)
    assert gw.calls == []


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
    probs = ValidateService(lk).check(cfg, "test", "1.0.0", terraform=True)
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
