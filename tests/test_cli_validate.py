"""``lambwright validate`` through the CLI."""

from __future__ import annotations

import yaml

from lambwright.cli import validate as validate_cli
from lambwright.cli.cli import cli
from tests.fakes import FakeStateGateway, configured


def write(tmp_path, env, terraform=False):
    raw = {
        "project": "app",
        "image": "reg/app:${version}",
        "environments": {"test": {"profile": "p"}},
        "functions": {"a": {"environment": env}},
    }
    if terraform:
        raw["terraform"] = {
            "statefile": "s3://bkt/tf.tfstate",
            "lookups": {"tok": "token"},
        }
    (tmp_path / "lambwright.yml").write_text(yaml.safe_dump(configured(raw)))
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n')
    return str(tmp_path / "lambwright.yml")


def test_exit_2_on_error_and_0_when_state_checks_out(runner, tmp_path, monkeypatch):
    bad = write(tmp_path, {"X": "${env.MISSING}"})
    result = runner.invoke(cli, ["validate", "test", "--config", bad])
    assert result.exit_code == 2
    assert "MISSING" in result.output

    fake = FakeStateGateway({"token": {"value": "s3cr3t-value", "sensitive": True}})
    monkeypatch.setattr(validate_cli, "BotocraftStateGateway", lambda: fake)
    good = write(tmp_path, {"X": "${terraform.tok}"}, terraform=True)
    result = runner.invoke(cli, ["validate", "test", "--config", good])
    assert result.exit_code == 0
    assert fake.calls


def test_sensitive_value_not_printed(runner, tmp_path, monkeypatch):
    fake = FakeStateGateway({"token": {"value": "s3cr3t-value", "sensitive": True}})
    monkeypatch.setattr(validate_cli, "BotocraftStateGateway", lambda: fake)
    cfg = write(tmp_path, {"X": "${terraform.tok}", "Y": "${env.NOPE}"}, terraform=True)
    result = runner.invoke(cli, ["validate", "test", "--config", cfg])
    assert result.exit_code == 2
    assert fake.calls
    assert "s3cr3t-value" not in result.output


def test_terraform_flag_is_gone(runner, tmp_path):
    cfg = write(tmp_path, {})
    result = runner.invoke(cli, ["validate", "test", "--config", cfg, "--terraform"])
    assert result.exit_code == 2
    assert "No such option" in result.output


def test_schema_needs_no_gateway(runner, monkeypatch):
    def boom():
        raise AssertionError("schema must not touch AWS")

    monkeypatch.setattr(validate_cli, "BotocraftStateGateway", boom)
    monkeypatch.setattr(validate_cli, "BotocraftGateway", boom)
    result = runner.invoke(cli, ["schema"])
    assert result.exit_code == 0
    assert '"project"' in result.output
