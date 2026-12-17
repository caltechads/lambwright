"""Exit codes of ``release`` and ``plan`` when Preflight or a Release fails."""

from __future__ import annotations

import io

import pytest
from rich.console import Console

from lambwright.cli import plan as plan_cli
from lambwright.cli import release as release_cli
from lambwright.cli import utils as cli_utils
from lambwright.cli.cli import cli
from lambwright.exc import AlarmReadError
from lambwright.services.gateway import AliasState
from tests.fakes import FakeCloudWatchGateway, FakeGateway, alarm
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
    assert result.exit_code == 2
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


class AliasGw(FakeGateway):
    """Serves a gradual Promote: live is Version 2 and Version 3 exists."""

    def __init__(self, profile, region):
        super().__init__()
        self.versions = ["1", "2", "3"]


class DemoteFailsGw(AliasGw):
    """The Demote itself fails: ``set_alias`` raises for ``live`` back to 2."""

    def set_alias(self, *args, **kwargs):
        version = args[2]
        routing = args[3] if len(args) > 3 else kwargs.get("routing")
        if routing is None and version == "2":
            raise RuntimeError("boom")
        return super().set_alias(*args, **kwargs)


class ChangedAliasGw(AliasGw):
    """Someone else moves ``live`` once the Promote has written a split."""

    def get_alias(self, n, a):
        if self.calls:
            return AliasState("9")
        return super().get_alias(n, a)


def _message(errors) -> str:
    """Return the error text with the panel border and padding removed."""
    lines = [ln.strip("│ ") for ln in errors.getvalue().splitlines() if "│" in ln]
    return " ".join(lines)


def _patch_alarms(monkeypatch, gateway, *readings):
    """Patch the Lambda, ECR and CloudWatch gateways; return the CloudWatch fake."""
    _patch(monkeypatch, gateway, Ecr)
    fake = FakeCloudWatchGateway(*readings)
    monkeypatch.setattr(release_cli, "BotocraftCloudWatchGateway", lambda p, r: fake)
    return fake


def _promote(runner, tmp_path, *extra):
    return runner.invoke(
        cli,
        [
            "promote",
            "test",
            "--version",
            "3",
            "--steps",
            "10,100",
            "--interval",
            "0",
            "--config",
            write(tmp_path),
            *extra,
        ],
    )


def test_alarm_stop_exits_1_with_message(runner, tmp_path, monkeypatch, errors):
    _patch_alarms(
        monkeypatch,
        AliasGw,
        [alarm(period=None, state="OK")],
        [alarm(period=None, state="ALARM")],
    )
    result = _promote(runner, tmp_path)
    assert result.exit_code == 1
    assert "alarm fired at 10% of version" in _message(errors)


def test_no_alarms_exits_2(runner, tmp_path, monkeypatch, errors):
    _patch_alarms(monkeypatch, AliasGw, [])
    result = _promote(runner, tmp_path)
    assert result.exit_code == 2
    assert "preflight failed: no alarms found" in _message(errors)


def test_unreadable_alarms_exit_2(runner, tmp_path, monkeypatch, errors):
    _patch_alarms(monkeypatch, AliasGw, AlarmReadError("AccessDenied", "no"))
    result = _promote(runner, tmp_path)
    assert result.exit_code == 2
    assert "preflight failed: cannot read the alarms" in _message(errors)


def test_changed_alias_exits_4(runner, tmp_path, monkeypatch, errors):
    _patch_alarms(monkeypatch, ChangedAliasGw, [alarm(period=None)])
    result = _promote(runner, tmp_path)
    assert result.exit_code == 4
    assert "live was changed during the Promote" in _message(errors)


def test_demote_failure_appends_command(runner, tmp_path, monkeypatch, errors):
    _patch_alarms(
        monkeypatch,
        DemoteFailsGw,
        [alarm(period=None, state="OK")],
        [alarm(period=None, state="ALARM")],
    )
    result = _promote(runner, tmp_path)
    assert result.exit_code == 1
    text = _message(errors)
    assert text.endswith("; run: lambwright demote test --function a --version 2")


def test_demote_failure_hint_on_release(runner, tmp_path, monkeypatch, errors):
    # Reads: the Release Preflight, the Promote Preflight, then the 10% Step.
    _patch_alarms(
        monkeypatch,
        DemoteFailsGw,
        [alarm(period=None, state="OK")],
        [alarm(period=None, state="OK")],
        [alarm(period=None, state="ALARM")],
    )
    result = runner.invoke(
        cli,
        [
            "release",
            "test",
            "--steps",
            "10,100",
            "--interval",
            "0",
            "--config",
            write(tmp_path),
        ],
    )
    assert result.exit_code == 1, _message(errors)
    assert _message(errors).endswith(
        "; run: lambwright demote test --function a --version 2"
    )


def test_instant_promote_builds_no_cloudwatch_calls(
    runner, tmp_path, monkeypatch, errors
):
    fake = _patch_alarms(monkeypatch, AliasGw)
    config = write(tmp_path)
    promote = ["promote", "test", "--version", "3", "--config", config]
    assert runner.invoke(cli, promote).exit_code == 0
    release = ["release", "test", "--no-promote", "--config", config]
    result = runner.invoke(cli, release)
    assert result.exit_code == 0, result.output + errors.getvalue()
    assert runner.invoke(cli, ["demote", "test", "--config", config]).exit_code == 0
    assert fake.calls == []


def test_demote_never_builds_a_cloudwatch_gateway(runner, tmp_path, monkeypatch):
    _patch(monkeypatch, AliasGw, Ecr)

    def forbidden(profile, region):
        raise AssertionError("demote must not build a CloudWatch gateway")

    monkeypatch.setattr(release_cli, "BotocraftCloudWatchGateway", forbidden)
    result = runner.invoke(cli, ["demote", "test", "--config", write(tmp_path)])
    assert result.exit_code == 0, result.output
