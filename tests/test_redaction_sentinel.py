"""A sensitive Lookup value must never reach any command's output or errors."""

from __future__ import annotations

import traceback

import pytest
import yaml

from lambwright.cli import plan as plan_cli
from lambwright.cli import release as release_cli
from lambwright.cli import validate as validate_cli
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


#: Where the sentinel is substituted: the Image, a Function environment, and a
#: memory field that makes pydantic raise a ValidationError.
PLACES = {
    "image": ("reg/app:${terraform.tok}", {"X": "ok"}, 256),
    "environment": ("reg/app:1.0.0", {"X": "${terraform.tok}"}, 256),
    "validation-error": ("reg/app:1.0.0", {"X": "ok"}, "${terraform.tok}"),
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


@pytest.mark.parametrize("verbose", [False, True], ids=["quiet", "verbose"])
@pytest.mark.parametrize("command", sorted(COMMANDS))
@pytest.mark.parametrize("place", sorted(PLACES))
def test_sentinel_never_leaves_the_process(
    runner, tmp_path, monkeypatch, place, command, verbose
):
    state = FakeStateGateway({"token": {"value": SENTINEL, "sensitive": True}})
    FakeGateway.exists = command != "release-preflight-fails"
    for module in (validate_cli, plan_cli, release_cli):
        monkeypatch.setattr(module, "BotocraftStateGateway", lambda: state)
        monkeypatch.setattr(module, "BotocraftGateway", FakeGateway, raising=False)
        monkeypatch.setattr(module, "BotocraftEcrGateway", FakeEcr, raising=False)
    cfg = _write(tmp_path, place)
    args = (["--verbose"] if verbose else []) + COMMANDS[command]
    result = runner.invoke(cli, [*args, "--config", cfg])

    seen = [result.output, result.stdout, result.stderr, str(result.exception)]
    if result.exc_info:
        seen.append("".join(traceback.format_exception(*result.exc_info)))
    seen.append(repr(result.exception))
    for text in seen:
        assert SENTINEL not in text, (command, place, verbose, text)
