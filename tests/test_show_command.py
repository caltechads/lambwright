"""``lambwright show`` exit codes, without a terminal and with a bad file."""

from __future__ import annotations

import io

import pytest
from rich.console import Console

from lambwright.cli import show as show_cli
from lambwright.cli import utils as cli_utils
from lambwright.cli.cli import cli
from lambwright.cli.show import ShowApp
from lambwright.models.inspection import FunctionSnapshot
from tests.test_cli_plan import write


class _Stream:
    """A stand-in stream whose ``isatty`` is fixed."""

    def __init__(self, tty: bool) -> None:
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


class _Sys:
    """``sys`` for the command, so a test can set each stream's ``isatty``."""

    def __init__(self, stdin_tty: bool, stdout_tty: bool) -> None:
        self.stdin = _Stream(stdin_tty)
        self.stdout = _Stream(stdout_tty)

    def __getattr__(self, name: str):
        import sys

        return getattr(sys, name)


class _NoSession:
    """A gateway constructor that does not open a session."""

    def __init__(self, *args, **kwargs) -> None:
        pass


def _tty(monkeypatch, stdin_tty: bool, stdout_tty: bool) -> None:
    monkeypatch.setattr(show_cli, "sys", _Sys(stdin_tty, stdout_tty))


@pytest.fixture
def errors(monkeypatch):
    """Capture what ``print_error`` writes."""
    buf = io.StringIO()
    monkeypatch.setattr(cli_utils, "stderr_console", Console(file=buf, width=10000))
    return buf


@pytest.mark.parametrize(
    ("stdin_tty", "stdout_tty"),
    [(True, False), (False, True)],
)
def test_not_a_tty_exits_2_and_names_status(runner, monkeypatch, stdin_tty, stdout_tty):
    """Either stream not being a terminal exits 2 before the screen exists."""
    constructed: list[object] = []

    class Spy:
        def __init__(self, *args, **kwargs) -> None:
            constructed.append(args)

        def run(self) -> None:
            raise AssertionError("app constructed")

    monkeypatch.setattr(show_cli, "ShowApp", Spy)
    _tty(monkeypatch, stdin_tty, stdout_tty)
    result = runner.invoke(cli, ["show", "test", "--config", "missing.yml"])
    assert result.exit_code == 2
    text = result.output + result.stderr
    assert "show needs a terminal" in text
    assert "lambwright status" in text
    assert constructed == []


def test_bad_config_exits_2(runner, tmp_path, monkeypatch, errors):
    """A missing file exits 2 on the same path ``status`` uses."""
    constructed: list[object] = []

    class Spy:
        def __init__(self, *args, **kwargs) -> None:
            constructed.append(args)

        def run(self) -> None:
            raise AssertionError("app constructed")

    monkeypatch.setattr(show_cli, "ShowApp", Spy)
    _tty(monkeypatch, True, True)
    missing = str(tmp_path / "missing.yml")
    result = runner.invoke(cli, ["show", "test", "--config", missing])
    assert result.exit_code == 2
    text = result.output + result.stderr + errors.getvalue()
    assert "cannot read" in text
    assert "show needs a terminal" not in text
    assert constructed == []


def test_snapshot_error_still_exits_0_on_quit(runner, tmp_path, monkeypatch):
    """An error row does not change the exit when ``ShowApp.run`` returns."""
    _tty(monkeypatch, True, True)
    monkeypatch.setattr(show_cli, "BotocraftGateway", _NoSession)
    monkeypatch.setattr(show_cli, "BotocraftParameterGateway", _NoSession)

    class Service:
        def __init__(self, gateway, parameters=None) -> None:
            pass

        def snapshot(self, specs, progress):
            for spec in specs:
                progress(spec.function_name)
            return (
                FunctionSnapshot(
                    name="a",
                    function_name="app-a-test",
                    error="missing shell",
                ),
            )

    monkeypatch.setattr(show_cli, "InspectionService", Service)
    original = ShowApp.run

    def quitting_run(self, *args, **kwargs):
        assert self.snapshot[0].error == "missing shell"

        async def press_q(pilot) -> None:
            await pilot.press("q")

        return original(self, headless=True, auto_pilot=press_q, size=(80, 24))

    monkeypatch.setattr(ShowApp, "run", quitting_run)
    result = runner.invoke(cli, ["show", "test", "--config", write(tmp_path)])
    assert result.exit_code == 0, result.output + result.stderr
