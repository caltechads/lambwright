"""A sensitive Lookup value must never reach any command's output or errors."""

from __future__ import annotations

import io
import json
import re
import sys
import traceback
from dataclasses import replace

import pytest
import yaml
from rich.console import Console

from lambwright.cli import plan as plan_cli
from lambwright.cli import release as release_cli
from lambwright.cli import secrets as secrets_cli
from lambwright.cli import utils as cli_utils
from lambwright.cli import validate as validate_cli
from lambwright.cli.cli import cli
from lambwright.services.gateway import AliasState, LiveConfiguration
from lambwright.services.lookups import LookupValues, Output
from tests.fakes import FakeParameterGateway, FakeStateGateway, configured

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
#: exercise redaction), and a memory field that loads and then fails at resolve
#: (this exercises the one-line error, which names the placeholder, not the value).
PLACES = {
    "image": ("reg/app:${terraform.tok}", {"X": "ok"}, 256),
    "environment": ("reg/app:1.0.0", {"X": "${terraform.tok}"}, 256),
    "environment-map": ("reg/app:1.0.0", "${terraform.tokmap}", 256),
    "load-config-rejects-placeholder": (
        "reg/app:1.0.0",
        {"X": "ok"},
        "${terraform.tok}",
    ),
}

COMMANDS = {
    "validate": ["validate", "test"],
    "validate-shells": ["validate", "test", "--shells"],
    "plan": ["plan", "test"],
    "status": ["status", "test"],
    "release": ["release", "test"],
    "release-preflight-fails": ["release", "test"],
    "promote": ["promote", "test", "--version", "3"],
    "demote": ["demote", "test"],
    "secrets-create": ["secrets", "create", "test"],
    "secrets-update": ["secrets", "update", "test"],
    "secrets-show": ["secrets", "show", "test"],
    "secrets-diff": ["secrets", "diff", "test"],
    "secrets-delete": ["secrets", "delete", "test"],
}

#: The Secret every sentinel config declares, and its Parameter.
SECRET_PATH = "/app/test/TOKEN"


def _write(tmp_path, place):
    image, env, memory = PLACES[place]
    raw = {
        "project": "app",
        "image": image,
        "environments": {"test": {"profile": "p", "env_files": [".env.test"]}},
        "terraform": {
            "statefile": "s3://bkt/tf.tfstate",
            "lookups": {"tok": "token", "tokmap": "tokmap"},
        },
        # The sensitive Lookup is also the Secret's KMS key.
        "secrets": {"default_kms_key_arn": "${terraform.tok}", "TOKEN": "${env.TOK}"},
        "functions": {"a": {"memory": memory, "environment": env}},
    }
    (tmp_path / ".env.test").write_text("TOK=plain-token\n")
    (tmp_path / "lambwright.yml").write_text(yaml.safe_dump(configured(raw)))
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n')
    return str(tmp_path / "lambwright.yml")


def _stored(value):
    """A Parameter Store holding ``value`` at the Secret's path, if any."""
    params = FakeParameterGateway()
    if value is not None:
        params.put(SECRET_PATH, value, "k")
    return params


def _patch_gateways(monkeypatch, state, gateway, ecr, params):
    """Point every command module at the fakes."""
    for module in (validate_cli, plan_cli, release_cli, secrets_cli):
        monkeypatch.setattr(module, "BotocraftStateGateway", lambda: state)
        monkeypatch.setattr(module, "BotocraftGateway", gateway, raising=False)
        monkeypatch.setattr(module, "BotocraftEcrGateway", ecr, raising=False)
        monkeypatch.setattr(
            module,
            "BotocraftParameterGateway",
            lambda profile, region: params,
            raising=False,
        )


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
    state = FakeStateGateway(
        {
            "token": {"value": value, "sensitive": sensitive},
            "tokmap": {"value": {"DB": value, "X": "ok"}, "sensitive": sensitive},
        }
    )
    _patch_gateways(monkeypatch, state, gateway, ecr, _stored("old-token"))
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
def test_placeholder_in_a_typed_field_loads_and_fails_at_resolve_without_leaking(
    runner, tmp_path, monkeypatch, consoles, argv
):
    result, _, _ = _invoke(
        runner, tmp_path, monkeypatch, consoles,
        place="load-config-rejects-placeholder", args=argv, gateway=FakeGateway, ecr=TagOkEcr,
    )  # fmt: skip
    assert result.exit_code != 0
    shown = consoles[1].getvalue() + result.output
    # One line naming the field and the placeholder (a name, not a value).  The
    # sensitive ``tokmap`` holds the leaf "ok", which every message masks, so
    # the placeholder's name is shown as ``${terraform.t***}``.
    lines = [line for line in shown.splitlines() if "functions.a.memory" in line]
    assert len(lines) == 1
    assert re.search(
        r"functions\.a\.memory: expected an integer, got text, "
        r"from \$\{terraform\.t\S*\}",
        lines[0],
    )
    assert SENTINEL not in shown
    assert "Input should" not in shown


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


@pytest.mark.parametrize("sensitive", [True, False], ids=["sensitive", "control"])
def test_sensitive_map_as_environment_shows_masked_in_plan(
    runner, tmp_path, monkeypatch, consoles, sensitive
):
    FakeGateway.exists = True
    result, seen, _ = _invoke(
        runner, tmp_path, monkeypatch, consoles,
        place="environment-map", args=["plan", "test"], gateway=FakeGateway,
        ecr=TagOkEcr, sensitive=sensitive,
    )  # fmt: skip
    assert result.exit_code == 0, _everything(seen)
    shown = consoles[0].getvalue() + result.output
    # The map's key is shown and its value masked; plan masks every variable.
    assert "environment.DB: added <unset> -> ***" in shown
    if sensitive:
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
    "validate": ["validate", "test", "--shells"],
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


# --- a Secret value read from an Env file -------------------------------------

ENV_SENTINEL = "ENVSENTINEL-p4ss-7c1"

#: Where the Env file value is used besides the Secret: the Image, a Function
#: environment variable, or nowhere else.
ENV_PLACES = {
    "image": ("reg/app:${env.TOK}", {"X": "ok"}),
    "environment": ("reg/app:1.0.0", {"X": "${env.TOK}"}),
    "secret-only": ("reg/app:1.0.0", {"X": "ok"}),
}

KMS = "arn:aws:kms:us-west-2:1:key/k"


def _write_env(tmp_path, place, value=ENV_SENTINEL):
    image, env = ENV_PLACES[place]
    raw = {
        "project": "app",
        "image": image,
        "environments": {"test": {"profile": "p", "env_files": [".env.test"]}},
        "secrets": {"default_kms_key_arn": KMS, "TOKEN": "${env.TOK}"},
        "functions": {"a": {"env_files": "a.env", "environment": env}},
    }
    (tmp_path / ".env.test").write_text(f"TOK={value}\n")
    (tmp_path / "a.env").write_text("OTHER=x-other\n")
    (tmp_path / "lambwright.yml").write_text(yaml.safe_dump(configured(raw)))
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n')
    return str(tmp_path / "lambwright.yml")


def _invoke_env(  # noqa: PLR0913
    runner, tmp_path, monkeypatch, consoles, *, place, args, gateway, params
):
    _patch_gateways(monkeypatch, FakeStateGateway(), gateway, TagOkEcr, params)
    cfg = _write_env(tmp_path, place)
    result = runner.invoke(cli, [*args, "--config", cfg])
    seen = [result.output, result.stdout, result.stderr, repr(result.exception)]
    seen.append(str(result.exception))
    if result.exc_info:
        seen.append("".join(traceback.format_exception(*result.exc_info)))
    seen.extend(buf.getvalue() for buf in consoles)
    return result, seen


@pytest.mark.parametrize("stored", ["old-token", None], ids=["stored", "absent"])
@pytest.mark.parametrize("verbose", [False, True], ids=["quiet", "verbose"])
@pytest.mark.parametrize("command", sorted(COMMANDS))
@pytest.mark.parametrize("place", sorted(ENV_PLACES))
def test_env_file_secret_sentinel_never_leaves_the_process(  # noqa: PLR0913
    runner, tmp_path, monkeypatch, consoles, place, command, verbose, stored
):
    FakeGateway.exists = command != "release-preflight-fails"
    args = (["--verbose"] if verbose else []) + COMMANDS[command]
    _, seen = _invoke_env(
        runner, tmp_path, monkeypatch, consoles,
        place=place, args=args, gateway=FakeGateway, params=_stored(stored),
    )  # fmt: skip
    for text in seen:
        assert ENV_SENTINEL not in text, (command, place, verbose, text)


class EnvExplodingGateway(FakeGateway):
    """Every Alias read fails with a message that echoes the Env file value."""

    def get_alias(self, name, alias):
        msg = f"boom reg/app:{ENV_SENTINEL} {ENV_SENTINEL!r}"
        raise RuntimeError(msg)


class EnvExplodingParameters(FakeParameterGateway):
    """Every write fails with a message that echoes the value."""

    def put(self, name, value, kms_key_arn):
        from lambwright.exc import ConfigurationError

        msg = f"cannot write {name}: {value!r}"
        raise ConfigurationError(msg)


#: Commands that fail with an error echoing the Env file value, and where the
#: config uses it.  ``release``, ``promote`` and ``status`` read the Env files
#: only for ``${env.X}`` in the settings (a Secret's value is never read by
#: them), so there the value is also a Function environment variable.
EXPLODING = {
    "release": (["release", "test"], EnvExplodingGateway, "old-token", "environment"),
    "promote": (
        ["promote", "test", "--version", "3"], EnvExplodingGateway, None, "environment"
    ),
    "status": (["status", "test"], EnvExplodingGateway, None, "environment"),
    "secrets-create": (["secrets", "create", "test"], FakeGateway, None, "secret-only"),
    "secrets-update": (
        ["secrets", "update", "test"], FakeGateway, "old-token", "secret-only"
    ),
}  # fmt: skip


@pytest.mark.parametrize("masked", [True, False], ids=["masked", "control"])
@pytest.mark.parametrize("verbose", [False, True], ids=["quiet", "verbose"])
@pytest.mark.parametrize("command", sorted(EXPLODING))
def test_env_file_value_in_error_text_is_masked(  # noqa: PLR0913
    runner, tmp_path, monkeypatch, consoles, command, verbose, masked
):
    """With the mask the value is gone; without it (control) the capture sees it."""
    from lambwright.services import env_files

    if not masked:
        monkeypatch.setattr(
            env_files.FunctionEnvValues, "redact", lambda self, text: text
        )
    argv, gateway, stored, place = EXPLODING[command]
    params = EnvExplodingParameters()
    if stored is not None:
        FakeParameterGateway.put(params, SECRET_PATH, stored, KMS)
    args = (["--verbose"] if verbose else []) + argv
    result, seen = _invoke_env(
        runner, tmp_path, monkeypatch, consoles,
        place=place, args=args, gateway=gateway, params=params,
    )  # fmt: skip
    assert result.exit_code == 1, _everything(seen)
    if masked:
        assert ENV_SENTINEL not in _everything(seen)
    else:
        assert ENV_SENTINEL in _everything(seen)


@pytest.mark.parametrize("command", ["plan", "release"])
def test_env_file_value_control_flows_without_the_mask(
    runner, tmp_path, monkeypatch, consoles, command
):
    """Positive control: the Image carries the value into the output unmasked."""
    from lambwright.services import env_files

    monkeypatch.setattr(env_files.FunctionEnvValues, "redact", lambda self, t: t)
    result, seen = _invoke_env(
        runner, tmp_path, monkeypatch, consoles,
        place="image", args=[command, "test"], gateway=FakeGateway,
        params=_stored("old-token"),
    )  # fmt: skip
    assert result.exit_code == 0, _everything(seen)
    assert ENV_SENTINEL in _everything(seen)


@pytest.mark.parametrize("command", ["plan", "release"])
def test_env_file_value_is_masked_in_successful_output(
    runner, tmp_path, monkeypatch, consoles, command
):
    result, seen = _invoke_env(
        runner, tmp_path, monkeypatch, consoles,
        place="image", args=[command, "test"], gateway=FakeGateway,
        params=_stored("old-token"),
    )  # fmt: skip
    assert result.exit_code == 0, _everything(seen)
    assert "reg/app:***" in _everything(seen)
    assert ENV_SENTINEL not in _everything(seen)


# --- unrelated Env values leave output alone -----------------------------------


class RoutedGateway(FakeGateway):
    """Live is 2 with 10% on 3, so the output holds ``1``, ``0.1`` and digits."""

    def get_alias(self, name, alias):
        return AliasState("2", routing={"3": 0.1})

    def list_versions(self, name):
        return ["1", "2", "3"]


def _write_unrelated(tmp_path):
    """A config that references no Env key; its Env file holds short values."""
    raw = {
        "project": "app",
        "image": "reg/app:1.0.0",
        "environments": {"test": {"profile": "p", "env_files": [".env.test"]}},
        "functions": {"a": {"environment": {"X": "ok"}}},
    }
    (tmp_path / ".env.test").write_text("DEBUG=1\nFLAG=true\nNAME=test\n")
    (tmp_path / "lambwright.yml").write_text(yaml.safe_dump(configured(raw)))
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n')
    return str(tmp_path / "lambwright.yml")


def _run_unrelated(runner, tmp_path, monkeypatch, args):
    _patch_gateways(
        monkeypatch, FakeStateGateway(), RoutedGateway, TagOkEcr, _stored(None)
    )
    return runner.invoke(cli, [*args, "--config", _write_unrelated(tmp_path)])


def test_unrelated_env_values_leave_status_text_alone(runner, tmp_path, monkeypatch):
    result = _run_unrelated(runner, tmp_path, monkeypatch, ["status", "test"])
    assert result.exit_code == 0, result.output
    assert result.output.strip() == (
        "app-a-test: live=2 routing=3=0.1 image=reg/app:1.0.0 versions=1,2,3"
    )


def test_unrelated_env_values_leave_status_json_valid(runner, tmp_path, monkeypatch):
    result = _run_unrelated(
        runner, tmp_path, monkeypatch, ["--output", "json", "status", "test"]
    )
    assert result.exit_code == 0, result.output
    [row] = json.loads(result.output)
    assert row["routing"] == {"3": 0.1}
    assert row["versions"] == ["1", "2", "3"]
    assert "***" not in result.output


def test_unrelated_env_values_leave_plan_output_alone(
    runner, tmp_path, monkeypatch, consoles
):
    result = _run_unrelated(runner, tmp_path, monkeypatch, ["plan", "test"])
    assert result.exit_code == 0, result.output
    # plan always hides environment values; the numbers must survive.
    assert "app-a-test: memory: 128 -> 256" in result.output
    assert "app-a-test: timeout: 3 -> 30" in result.output


def test_unrelated_env_values_leave_release_output_alone(
    runner, tmp_path, monkeypatch, consoles
):
    result = _run_unrelated(runner, tmp_path, monkeypatch, ["release", "test"])
    assert result.exit_code == 0, result.output
    text = result.output + consoles[0].getvalue() + consoles[1].getvalue()
    assert "app-a-test: update code -> reg/app:1.0.0" in text
    assert "***" not in text


#: The Image has no ``:``, so resolving it fails with a message that echoes it.
BAD_IMAGE = "reg/app${env.TOK}"


@pytest.mark.parametrize("masked", [True, False], ids=["masked", "control"])
def test_validate_masks_an_env_value_in_the_image_error(
    runner, tmp_path, monkeypatch, consoles, masked
):
    """Without the Env mask in ``validate`` (control) the value is printed."""
    from lambwright.services import env_files

    if not masked:
        monkeypatch.setattr(env_files.FunctionEnvValues, "redact", lambda self, t: t)
    monkeypatch.setitem(ENV_PLACES, "bad-image", (BAD_IMAGE, {"X": "ok"}))
    result, seen = _invoke_env(
        runner, tmp_path, monkeypatch, consoles,
        place="bad-image", args=["validate", "test"], gateway=FakeGateway,
        params=_stored(None),
    )  # fmt: skip
    assert result.exit_code == 2, _everything(seen)  # noqa: PLR2004
    assert "must have a tag" in result.output
    assert (ENV_SENTINEL in _everything(seen)) is not masked


#: Every command that resolves the file through ``_build_specs`` (not ``validate``).
RESOLVING = {
    **{name: argv for name, argv in COMMANDS.items() if argv[0] != "validate"},
    "secrets-sync": ["secrets", "sync", "test", "--function", "a", "--output"],
}


@pytest.mark.parametrize("verbose", [False, True], ids=["quiet", "verbose"])
@pytest.mark.parametrize("command", sorted(RESOLVING))
def test_resolve_error_masks_an_env_value_in_every_command(  # noqa: PLR0913
    runner, tmp_path, monkeypatch, consoles, command, verbose
):
    """The Image error echoes the Env value; no command may print it."""
    monkeypatch.setitem(ENV_PLACES, "bad-image", (BAD_IMAGE, {"X": "ok"}))
    argv = RESOLVING[command]
    if argv[-1] == "--output":
        argv = [*argv, str(tmp_path / "local.env")]
    args = (["--verbose"] if verbose else []) + argv
    result, seen = _invoke_env(
        runner, tmp_path, monkeypatch, consoles,
        place="bad-image", args=args, gateway=FakeGateway, params=_stored(None),
    )  # fmt: skip
    assert result.exit_code == 2, _everything(seen)  # noqa: PLR2004
    assert "must have a tag" in _everything(seen)
    assert ENV_SENTINEL not in _everything(seen)


@pytest.mark.parametrize("command", ["plan", "secrets-diff"])
def test_resolve_error_control_shows_the_env_value_without_the_mask(
    runner, tmp_path, monkeypatch, consoles, command
):
    """Positive control: without the Env mask the Image error carries the value."""
    from lambwright.services import env_files

    monkeypatch.setattr(env_files.FunctionEnvValues, "redact", lambda self, t: t)
    monkeypatch.setitem(ENV_PLACES, "bad-image", (BAD_IMAGE, {"X": "ok"}))
    result, seen = _invoke_env(
        runner, tmp_path, monkeypatch, consoles,
        place="bad-image", args=RESOLVING[command], gateway=FakeGateway,
        params=_stored(None),
    )  # fmt: skip
    assert result.exit_code == 2, _everything(seen)  # noqa: PLR2004
    assert ENV_SENTINEL in _everything(seen)


def test_sensitive_list_and_map_leaves_never_survive_any_rendering():
    value = {"db": [SENTINEL, {"pw": SENTINEL + "-2"}], "port": 54321}
    values = LookupValues({"T": "token"}, {"token": Output(value, sensitive=True)})
    for text in (str(value), repr(value), json.dumps(value), json.dumps([value])):
        masked = values.redact(text)
        assert SENTINEL not in masked
        assert "54321" not in masked
