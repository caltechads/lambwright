"""Exit codes of ``release`` and ``plan`` when Preflight or a Release fails."""

from __future__ import annotations

import io

import pytest
from rich.console import Console

from lambwright.cli import plan as plan_cli
from lambwright.cli import release as release_cli
from lambwright.cli import utils as cli_utils
from lambwright.cli.cli import cli
from tests.test_cli_plan import Ecr, Gw, write


@pytest.fixture
def errors(monkeypatch):
    """Capture what ``print_error`` writes."""
    buf = io.StringIO()
    monkeypatch.setattr(cli_utils, "stderr_console", Console(file=buf, width=10000))
    return buf


class MissingEcr(Ecr):
    def tag_exists(self, image):
        return False


class NoAliasGw(Gw):
    """Preflight passes; the live Alias is missing, a plain ``ReleaseError``."""

    def get_alias(self, name, alias):
        msg = f"alias {alias} does not exist on {name}"
        raise LookupError(msg)


def _patch(monkeypatch, gateway, ecr):
    for module in (plan_cli, release_cli):
        monkeypatch.setattr(module, "BotocraftGateway", gateway)
        monkeypatch.setattr(module, "BotocraftEcrGateway", ecr)


@pytest.mark.parametrize("command", ["release", "plan"])
def test_preflight_failure_exits_2_and_names_every_failing_check(
    runner, tmp_path, monkeypatch, errors, command
):
    Gw.exists = False
    _patch(monkeypatch, Gw, MissingEcr)
    result = runner.invoke(cli, [command, "test", "--config", write(tmp_path)])
    assert result.exit_code == 2  # noqa: PLR2004
    text = result.output + errors.getvalue()
    assert "app-a-test" in text
    assert "reg/app:1.0.0" in text


def test_release_error_that_is_not_preflight_still_exits_1(
    runner, tmp_path, monkeypatch, errors
):
    Gw.exists = True
    _patch(monkeypatch, NoAliasGw, Ecr)
    result = runner.invoke(cli, ["release", "test", "--config", write(tmp_path)])
    assert result.exit_code == 1
    assert "does not exist" in result.output + errors.getvalue()


def test_promote_release_error_still_exits_1(runner, tmp_path, monkeypatch):
    _patch(monkeypatch, NoAliasGw, Ecr)
    result = runner.invoke(
        cli, ["promote", "test", "--version", "3", "--config", write(tmp_path)]
    )
    assert result.exit_code == 1
