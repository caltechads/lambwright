"""``lambwright validate`` through the CLI."""

from __future__ import annotations

import yaml

from lambwright.cli import validate as validate_cli
from lambwright.cli.cli import cli
from tests.fakes import FakeStateGateway


def write(tmp_path, env, terraform=False):
    raw = {
        "project": "app",
        "package": "app",
        "image": "reg/app:${version}",
        "environments": {"test": {"profile": "p"}},
        "functions": {"a": {"environment": env}},
    }
    if terraform:
        raw["terraform"] = {
            "statefile": "s3://bkt/tf.tfstate",
            "lookups": {"tok": "token"},
        }
    (tmp_path / "lambwright.yml").write_text(yaml.safe_dump(raw))
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n')
    return str(tmp_path / "lambwright.yml")


def test_exit_2_on_error_and_0_on_warning_only(runner, tmp_path):
    bad = write(tmp_path, {"X": "${env.MISSING}"})
    result = runner.invoke(cli, ["validate", "test", "--config", bad])
    assert result.exit_code == 2
    assert "MISSING" in result.output

    good = write(tmp_path, {"X": "${terraform.tok}"}, terraform=True)
    result = runner.invoke(cli, ["validate", "test", "--config", good])
    assert result.exit_code == 0
    assert "not checked" in result.output


def test_sensitive_value_not_printed(runner, tmp_path, monkeypatch):
    fake = FakeStateGateway({"token": {"value": "s3cr3t-value", "sensitive": True}})
    monkeypatch.setattr(validate_cli, "BotocraftStateGateway", lambda: fake)
    cfg = write(tmp_path, {"X": "${terraform.tok}", "Y": "${env.NOPE}"}, terraform=True)
    result = runner.invoke(cli, ["validate", "test", "--config", cfg, "--terraform"])
    assert result.exit_code == 2
    assert fake.calls
    assert "s3cr3t-value" not in result.output
