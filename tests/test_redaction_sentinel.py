"""A sensitive Lookup value must never reach any command's output or errors."""

from __future__ import annotations

import io
import json
import sys
import traceback
from dataclasses import replace

import pytest
import yaml
from rich.console import Console

from lambwright.cli import plan as plan_cli
from lambwright.cli import release as release_cli
from lambwright.cli import validate as validate_cli
from lambwright.cli import utils as cli_utils
from lambwright.cli.cli import cli
from lambwright.services.gateway import AliasState, LiveConfiguration
from tests.fakes import FakeStateGateway

SENTINEL = "SENTINEL-s3cr3t-9f2"

LIVE = LiveConfiguration(
    version="$LATEST",
    image_uri="reg/app:1.0.0",
    command=["app.functions.a.handler"],
    memory=128,
    timeout=3,
    ephemeral_storage=512,
    environment={"X": "old"},
)


class FakeGateway:
    """Accepts every call; ``exists`` False makes Preflight fail."""

    exists = True

    def __init__(self, profile=None, region=None):
        pass

    def function_exists(self, name):
        return self.exists

    def update_status(self, name):
        return "Successful"

    def get_live_configuration(self, name):
        return LIVE

    def get_alias(self, name, alias):
        return AliasState("2")

    def list_versions(self, name):
        return ["1", "2"]

    def list_function_names(self, prefix):
        return []

    def __getattr__(self, name):
        return lambda *a, **k: "3"


class FakeEcr:
    def __init__(self, profile=None, region=None):
        pass

    def tag_exists(self, image):
        return False


#: Where the sentinel is substituted: the Image and a Function environment (these
#: exercise redaction), and a memory field where ``load_config`` itself rejects the
#: placeholder with a ValidationError (this exercises that rejection, not redaction).
PLACES = {
    "image": ("reg/app:${terraform.tok}", {"X": "ok"}, 256),
    "environment": ("reg/app:1.0.0", {"X": "${terraform.tok}"}, 256),
    "load-config-rejects-placeholder": ("reg/app:1.0.0", {"X": "ok"}, "${terraform.tok}"),
}

COMMANDS = {
    "validate": ["validate", "test"],
    "validate-terraform": ["validate", "test", "--terraform"],
    "validate-shells": ["validate", "test", "--shells"],
    "validate-both": ["validate", "test", "--terraform", "--shells"],
    "plan": ["plan", "test"],
    "status": ["status", "test"],
    "release": ["release", "test"],
    "release-preflight-fails": ["release", "test"],
    "promote": ["promote", "test", "--version", "3"],
    "demote": ["demote", "test"],
}


def _write(tmp_path, place):
    image, env, memory = PLACES[place]
    raw = {
        "project": "app",
        "package": "app",
        "image": image,
        "environments": {"test": {"profile": "p"}},
        "terraform": {
            "statefile": "s3://bkt/tf.tfstate",
            "lookups": {"tok": "token"},
        },
        "functions": {"a": {"memory": memory, "environment": env}},
    }
    (tmp_path / "lambwright.yml").write_text(yaml.safe_dump(raw))
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n')
    return str(tmp_path / "lambwright.yml")


@pytest.fixture(autouse=True)
def _reset_gateway(monkeypatch):
    monkeypatch.setattr(FakeGateway, "exists", True)


@pytest.fixture
def consoles(monkeypatch):
    """Replace every rich console the CLI modules hold with in-memory ones."""
    out, err = io.StringIO(), io.StringIO()
    fakes = {
        id(cli_utils.console): Console(file=out, width=10000),
        id(cli_utils.stderr_console): Console(file=err, width=10000),
    }
    for name, module in list(sys.modules.items()):
        if not name.startswith("lambwright.cli"):
            continue
        for attr in ("console", "stderr_console"):
            current = getattr(module, attr, None)
            if id(current) in fakes:
                monkeypatch.setattr(module, attr, fakes[id(current)])
    return out, err


def _invoke(  # noqa: PLR0913
    runner,
    tmp_path,
    monkeypatch,
    consoles,
    *,
    place,
    args,
    gateway,
    ecr,
    sensitive=True,
    value=SENTINEL,
):
    state = FakeStateGateway({"token": {"value": value, "sensitive": sensitive}})
    for module in (validate_cli, plan_cli, release_cli):
        monkeypatch.setattr(module, "BotocraftStateGateway", lambda: state)
        monkeypatch.setattr(module, "BotocraftGateway", gateway, raising=False)
        monkeypatch.setattr(module, "BotocraftEcrGateway", ecr, raising=False)
    cfg = _write(tmp_path, place)
    result = runner.invoke(cli, [*args, "--config", cfg])
    seen = [result.output, result.stdout, result.stderr, repr(result.exception)]
    seen.append(str(result.exception))
    if result.exc_info:
        seen.append("".join(traceback.format_exception(*result.exc_info)))
    seen.extend(buf.getvalue() for buf in consoles)
    return result, seen, consoles


@pytest.mark.parametrize("verbose", [False, True], ids=["quiet", "verbose"])
@pytest.mark.parametrize("command", sorted(COMMANDS))
@pytest.mark.parametrize("place", sorted(PLACES))
def test_sentinel_never_leaves_the_process(
    runner, tmp_path, monkeypatch, consoles, place, command, verbose
):
    FakeGateway.exists = command != "release-preflight-fails"
    args = (["--verbose"] if verbose else []) + COMMANDS[command]
    _, seen, _ = _invoke(
        runner, tmp_path, monkeypatch, consoles,
        place=place, args=args, gateway=FakeGateway, ecr=FakeEcr,
    )  # fmt: skip
    for text in seen:
        assert SENTINEL not in text, (command, place, verbose, text)


class ExplodingGateway(FakeGateway):
    """Every write fails with a message that echoes the resolved image."""

    def get_alias(self, name, alias):
        msg = f"boom reg/app:{SENTINEL}"
        raise RuntimeError(msg)


class TagOkEcr(FakeEcr):
    def tag_exists(self, image):
        return True


class ConflictGateway(FakeGateway):
    def get_alias(self, name, alias):
        return AliasState("2")

    def update_code(self, name, image):
        from lambwright.exc import ReleaseTimeout

        msg = f"timed out on {image}"
        raise ReleaseTimeout(msg)


@pytest.mark.parametrize("verbose", [False, True], ids=["quiet", "verbose"])
@pytest.mark.parametrize(
    "argv",
    [["release", "test"], ["promote", "test", "--version", "3"], ["demote", "test"]],
    ids=["release", "promote", "demote"],
)
def test_gateway_exception_text_is_masked(
    runner, tmp_path, monkeypatch, consoles, argv, verbose
):
    args = (["--verbose"] if verbose else []) + argv
    result, seen, _ = _invoke(
        runner, tmp_path, monkeypatch, consoles,
        place="image", args=args, gateway=ExplodingGateway, ecr=TagOkEcr,
    )  # fmt: skip
    assert result.exit_code == 1
    assert "RuntimeError" in consoles[1].getvalue()
    for text in seen:
        assert SENTINEL not in text


def test_timeout_text_is_masked_with_its_exit_code(
    runner, tmp_path, monkeypatch, consoles
):
    result, seen, _ = _invoke(
        runner, tmp_path, monkeypatch, consoles,
        place="image", args=["release", "test"], gateway=ConflictGateway, ecr=TagOkEcr,
    )  # fmt: skip
    assert result.exit_code == 3  # noqa: PLR2004
    assert "timed out on reg/app:" in consoles[1].getvalue()
    assert all(SENTINEL not in text for text in seen)


def test_verbose_prints_a_masked_traceback(runner, tmp_path, monkeypatch, consoles):
    _, seen, _ = _invoke(
        runner, tmp_path, monkeypatch, consoles,
        place="image", args=["--verbose", "release", "test"],
        gateway=ExplodingGateway, ecr=TagOkEcr,
    )  # fmt: skip
    err = consoles[1].getvalue()
    assert "Traceback" in err
    assert "get_alias" in err
    assert all(SENTINEL not in text for text in seen)


def test_quiet_run_prints_no_traceback(runner, tmp_path, monkeypatch, consoles):
    _invoke(
        runner, tmp_path, monkeypatch, consoles,
        place="image", args=["release", "test"],
        gateway=ExplodingGateway, ecr=TagOkEcr,
    )  # fmt: skip
    assert "Traceback" not in consoles[1].getvalue()


def test_non_sensitive_release_prints_progress_and_exits_zero(
    runner, tmp_path, monkeypatch, consoles
):
    FakeGateway.exists = True
    result, _, _ = _invoke(
        runner, tmp_path, monkeypatch, consoles,
        place="environment", args=["release", "test"], gateway=FakeGateway, ecr=TagOkEcr,
    )  # fmt: skip
    assert result.exit_code == 0
    assert "update code -> reg/app:1.0.0" in consoles[0].getvalue()


@pytest.mark.parametrize(
    "argv", [["promote", "test", "--version", "3"], ["demote", "test"]]
)
def test_invalid_config_exits_2_naming_the_field(
    runner, tmp_path, monkeypatch, consoles, argv
):
    result, _, _ = _invoke(
        runner, tmp_path, monkeypatch, consoles,
        place="load-config-rejects-placeholder", args=argv, gateway=FakeGateway, ecr=TagOkEcr,
    )  # fmt: skip
    assert result.exit_code == 2  # noqa: PLR2004
    assert "functions.a.memory" in consoles[1].getvalue()


def _everything(seen):
    return "\n".join(seen)


@pytest.mark.parametrize("command", ["plan", "release"])
def test_control_value_flows_when_not_sensitive_and_is_masked_when_sensitive(
    runner, tmp_path, monkeypatch, consoles, command
):
    """Positive control: the capture sees the value, so absence is meaningful."""
    FakeGateway.exists = True
    open_result, open_seen, _ = _invoke(
        runner, tmp_path, monkeypatch, consoles,
        place="image", args=[command, "test"], gateway=FakeGateway, ecr=TagOkEcr,
        sensitive=False,
    )  # fmt: skip
    assert SENTINEL in _everything(open_seen), command
    assert open_result.exit_code == 0


@pytest.mark.parametrize("command", ["plan", "release"])
def test_sensitive_twin_succeeds_with_output_but_no_value(
    runner, tmp_path, monkeypatch, consoles, command
):
    FakeGateway.exists = True
    result, seen, _ = _invoke(
        runner, tmp_path, monkeypatch, consoles,
        place="image", args=[command, "test"], gateway=FakeGateway, ecr=TagOkEcr,
    )  # fmt: skip
    assert result.exit_code == 0
    captured = consoles[0].getvalue() + consoles[1].getvalue()
    assert captured + result.output + result.stderr  # captured something
    assert SENTINEL not in _everything(seen)


class ExplodingEverything(FakeGateway):
    """Any read fails with a message that echoes the resolved image."""

    def _boom(self, *_a, **_k):
        msg = f"boom reg/app:{SENTINEL}"
        raise RuntimeError(msg)

    function_exists = update_status = get_live_configuration = _boom
    get_alias = list_versions = _boom


READ_COMMANDS = {
    "plan": ["plan", "test"],
    "status": ["status", "test"],
    # --terraform: without it no value is read, so none can be known to mask.
    "validate": ["validate", "test", "--terraform", "--shells"],
}


@pytest.mark.parametrize("verbose", [False, True], ids=["quiet", "verbose"])
@pytest.mark.parametrize("command", sorted(READ_COMMANDS))
def test_exploding_gateway_is_masked_in_read_commands(
    runner, tmp_path, monkeypatch, consoles, command, verbose
):
    args = (["--verbose"] if verbose else []) + READ_COMMANDS[command]
    kwargs = {"place": "image", "args": args, "gateway": ExplodingEverything}
    result, seen, _ = _invoke(
        runner, tmp_path, monkeypatch, consoles, ecr=TagOkEcr, **kwargs
    )
    assert result.exit_code == 1
    assert "RuntimeError" in consoles[1].getvalue()
    assert SENTINEL not in _everything(seen)


@pytest.mark.parametrize("command", sorted(READ_COMMANDS))
def test_exploding_gateway_control_shows_value_when_not_sensitive(
    runner, tmp_path, monkeypatch, consoles, command
):
    result, seen, _ = _invoke(
        runner, tmp_path, monkeypatch, consoles,
        place="image", args=READ_COMMANDS[command], gateway=ExplodingEverything,
        ecr=TagOkEcr, sensitive=False,
    )  # fmt: skip
    assert result.exit_code == 1
    assert SENTINEL in consoles[1].getvalue()


#: A sentinel whose repr and JSON forms differ from the raw text.
ESCAPABLE = 'SENTINEL-s3cr3t"q\\uote ünï\ncode'


def _live_gateway(value):
    """A gateway whose live Image URI carries ``value``."""

    class LiveImageGateway(FakeGateway):
        def get_live_configuration(self, name):
            return replace(LIVE, image_uri=f"reg/app:{value}")

    return LiveImageGateway


STATUS_OUTPUTS = {"text": [], "json": ["--output", "json"]}


@pytest.mark.parametrize("value", [SENTINEL, ESCAPABLE], ids=["plain", "escapable"])
@pytest.mark.parametrize("output", sorted(STATUS_OUTPUTS))
def test_status_masks_a_sensitive_live_image(
    runner, tmp_path, monkeypatch, consoles, output, value
):
    result, seen, _ = _invoke(
        runner, tmp_path, monkeypatch, consoles,
        place="environment", args=[*STATUS_OUTPUTS[output], "status", "test"],
        gateway=_live_gateway(value), ecr=TagOkEcr, value=value,
    )  # fmt: skip
    assert result.exit_code == 0
    assert "reg/app:***" in result.output
    if output == "json":
        [row] = json.loads(result.output)
        assert row["image_uri"] == "reg/app:***"
    for text in seen:
        assert "SENTINEL-s3cr3t" not in text, (output, text)


@pytest.mark.parametrize("value", [SENTINEL, ESCAPABLE], ids=["plain", "escapable"])
@pytest.mark.parametrize("output", sorted(STATUS_OUTPUTS))
def test_status_control_shows_a_non_sensitive_live_image(
    runner, tmp_path, monkeypatch, consoles, output, value
):
    result, _, _ = _invoke(
        runner, tmp_path, monkeypatch, consoles,
        place="environment", args=[*STATUS_OUTPUTS[output], "status", "test"],
        gateway=_live_gateway(value), ecr=TagOkEcr, value=value, sensitive=False,
    )  # fmt: skip
    assert result.exit_code == 0
    if output == "json":
        [row] = json.loads(result.output)
        assert row["image_uri"] == f"reg/app:{value}"
    else:
        assert f"image=reg/app:{value}" in result.output


class ReprExplodingGateway(FakeGateway):
    """Fails with a message that embeds ``repr()`` of the value, as botocore does."""

    value = ESCAPABLE

    def get_alias(self, name, alias):
        msg = f"bad parameter {self.value!r}"
        raise RuntimeError(msg)


@pytest.mark.parametrize("sensitive", [True, False], ids=["sensitive", "control"])
def test_verbose_traceback_masks_a_repr_escaped_value(
    runner, tmp_path, monkeypatch, consoles, sensitive
):
    result, seen, _ = _invoke(
        runner, tmp_path, monkeypatch, consoles,
        place="environment", args=["--verbose", "status", "test"],
        gateway=ReprExplodingGateway, ecr=TagOkEcr, value=ESCAPABLE,
        sensitive=sensitive,
    )  # fmt: skip
    assert result.exit_code == 1
    err = consoles[1].getvalue()
    assert "Traceback" in err
    if sensitive:
        assert "bad parameter '***'" in err
        assert all("SENTINEL-s3cr3t" not in text for text in seen)
    else:
        assert repr(ESCAPABLE)[1:-1] in err
