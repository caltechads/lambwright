"""``lambwright plan`` through the CLI."""

from __future__ import annotations

from dataclasses import replace

import yaml

from lambwright.cli import plan as plan_cli
from lambwright.cli.cli import cli
from lambwright.services.gateway import LiveConfiguration
from tests.fakes import FakeStateGateway, configured


BASE = LiveConfiguration(
    version="$LATEST",
    image_uri="reg/app:1.0.0",
    command=["app.functions.a.handler"],
    memory=128,
    timeout=3,
    ephemeral_storage=512,
    environment={},
)


class Gw:
    exists = True
    live = BASE

    def __init__(self, profile, region):
        pass

    def function_exists(self, name):
        return self.exists

    def update_status(self, name):
        return ""

    def get_live_configuration(self, name):
        if not self.exists:
            raise LookupError(name)
        return self.live

    def __getattr__(self, name):
        raise AssertionError(f"write call {name}")


class Ecr:
    def __init__(self, profile, region):
        pass

    def tag_exists(self, image):
        return True


def write(tmp_path, env=None, terraform=False, env_files=None, vpc=None):
    raw = {
        "project": "app",
        "image": "reg/app:${version}",
        "environments": {"test": {"profile": "p", "env_files": env_files or []}},
        "functions": {"a": {"memory": 256, "environment": env or {}}},
    }
    if vpc is not None:
        raw["functions"]["a"]["vpc"] = vpc
    if terraform:
        raw["terraform"] = {
            "statefile": "s3://bkt/tf.tfstate",
            "lookups": {"tok": "token"},
        }
    (tmp_path / "lambwright.yml").write_text(yaml.safe_dump(configured(raw)))
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n')
    return str(tmp_path / "lambwright.yml")


def patch(monkeypatch, exists=True, state=None):
    Gw.exists = exists
    Gw.live = BASE
    monkeypatch.setattr(plan_cli, "BotocraftGateway", Gw)
    monkeypatch.setattr(plan_cli, "BotocraftEcrGateway", Ecr)
    if state is not None:
        monkeypatch.setattr(plan_cli, "BotocraftStateGateway", lambda: state)


def test_plan_prints_changes_and_exits_0(runner, tmp_path, monkeypatch):
    patch(monkeypatch)
    result = runner.invoke(cli, ["plan", "test", "--config", write(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "memory" in result.output
    assert "128" in result.output
    assert "256" in result.output


def test_plan_prints_the_vpc_binding_change(runner, tmp_path, monkeypatch):
    patch(monkeypatch)
    vpc = {"subnets": ["subnet-1", "subnet-2"], "security_groups": ["sg-1"]}
    cfg = write(tmp_path, vpc=vpc)
    result = runner.invoke(cli, ["plan", "test", "--config", cfg])
    assert result.exit_code == 0, result.output
    assert "vpc.subnets" in result.output
    assert "subnet-1" in result.output
    assert "vpc.security_groups" in result.output


def test_plan_missing_shell_exits_2_without_crash(runner, tmp_path, monkeypatch):
    patch(monkeypatch, exists=False)
    result = runner.invoke(cli, ["plan", "test", "--config", write(tmp_path)])
    assert result.exit_code == 2
    assert "app-a-test" in result.output


def test_plan_does_not_print_sensitive_value(runner, tmp_path, monkeypatch):
    state = FakeStateGateway({"token": {"value": "s3cr3t-value", "sensitive": True}})
    patch(monkeypatch, state=state)
    Gw.live = replace(BASE, environment={"X": "s3cr3t-value"})
    cfg = write(tmp_path, {"X": "${terraform.tok}", "Y": "${terraform.tok}"}, True)
    result = runner.invoke(cli, ["plan", "test", "--config", cfg])
    assert result.exit_code == 0, result.output
    assert state.calls
    assert "s3cr3t-value" not in result.output
    assert "***" in result.output


def test_plan_unreadable_image_is_not_reported_as_no_changes(
    runner, tmp_path, monkeypatch
):
    patch(monkeypatch)
    Gw.live = replace(BASE, image_uri=None, memory=256, timeout=30)
    cfg = write(tmp_path)
    result = runner.invoke(cli, ["plan", "test", "--config", cfg])
    assert result.exit_code == 0
    assert (
        "image: not compared (live image not readable via botocraft)" in result.output
    )
    assert "will release reg/app:1.0.0" in result.output
    assert "no configuration changes; image not compared" in result.output


def test_plan_never_prints_environment_values(runner, tmp_path, monkeypatch):
    patch(monkeypatch)
    Gw.live = replace(BASE, environment={"OLD": "live-sentinel", "K": "live-k"})
    (tmp_path / ".env").write_text("SECRET=file-sentinel\n")
    cfg = write(
        tmp_path, {"K": "${env.SECRET}", "L": "literal-sentinel"}, env_files=[".env"]
    )
    result = runner.invoke(cli, ["plan", "test", "--config", cfg])
    assert result.exit_code == 0, result.output
    assert "sentinel" not in result.output
    assert "environment.K: changed" in result.output
    assert "environment.L: added" in result.output
    assert "environment.OLD: removed" in result.output


def test_status_prints_json_and_table(runner, tmp_path, monkeypatch):
    import json

    from lambwright.services.gateway import AliasState

    patch(monkeypatch)
    Gw.get_alias = lambda self, n, a: AliasState("3", {"4": 0.1})
    Gw.list_versions = lambda self, n: ["2", "3", "10"]
    cfg = write(tmp_path)
    try:
        table = runner.invoke(cli, ["status", "test", "--config", cfg])
        as_json = runner.invoke(
            cli, ["--output", "json", "status", "test", "--config", cfg]
        )
    finally:
        del Gw.get_alias, Gw.list_versions
    assert table.exit_code == 0, table.output
    assert "live=3" in table.output
    assert json.loads(as_json.output)[0]["versions"] == ["2", "3", "10"]


def test_status_missing_alias_exits_nonzero(runner, tmp_path, monkeypatch):
    patch(monkeypatch)

    def missing(self, n, a):
        raise LookupError("alias live does not exist on app-a-test")

    Gw.get_alias = missing
    try:
        result = runner.invoke(cli, ["status", "test", "--config", write(tmp_path)])
    finally:
        del Gw.get_alias
    assert result.exit_code == 1


def test_plan_and_status_need_no_env_file_without_env_references(
    runner, tmp_path, monkeypatch
):
    from lambwright.services.gateway import AliasState

    patch(monkeypatch)
    Gw.get_alias = lambda self, n, a: AliasState("3", {})
    Gw.list_versions = lambda self, n: ["3"]
    cfg = write(tmp_path, env_files=[".env.missing"])
    try:
        plan = runner.invoke(cli, ["plan", "test", "--config", cfg])
        status = runner.invoke(cli, ["status", "test", "--config", cfg])
    finally:
        del Gw.get_alias, Gw.list_versions
    assert plan.exit_code == 0, plan.output
    assert status.exit_code == 0, status.output
