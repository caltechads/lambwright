"""Tests for layered Env files."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from lambwright.exc import ConfigurationError
from lambwright.models.config import Config, SecretSpec
from lambwright.services.env_files import (
    EnvFileLayers,
    EnvValues,
    FunctionEnvValues,
    consumed_keys,
)
from lambwright.services.replacements import ReplacementValues
from tests.fakes import configured

REPL = ReplacementValues("proj", "prod", "1.2.3").values("fn")


def test_later_file_overrides_earlier_and_origin_names_it(tmp_path: Path) -> None:
    (tmp_path / "a.env").write_text("A=1\nB=from-a\n")
    (tmp_path / "b.env").write_text("B=from-b\nC=3\n")
    got = EnvFileLayers(tmp_path).load(["a.env", "b.env"], REPL)
    assert got.values == {"A": "1", "B": "from-b", "C": "3"}
    assert got.origin["A"].endswith("a.env")
    assert got.origin["B"].endswith("b.env")
    assert got.origin["C"].endswith("b.env")


def test_relative_paths_resolve_against_base_dir_not_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = tmp_path / "base"
    other = tmp_path / "other"
    base.mkdir()
    other.mkdir()
    (base / "x.env").write_text("K=v\n")
    monkeypatch.chdir(other)
    assert EnvFileLayers(base).load(["x.env"], REPL).values == {"K": "v"}


def test_lambwright_placeholders_in_path_are_replaced(tmp_path: Path) -> None:
    (tmp_path / "proj-prod-fn.env").write_text("A=1\n")
    (tmp_path / "prod-1.2.3.env").write_text("B=2\n")
    (tmp_path / "proj.env").write_text("C=3\n")
    got = EnvFileLayers(tmp_path).load(
        [
            "${lambwright.project}-${lambwright.environment}-${lambwright.function}.env",
            "${environment}-${version}.env",
            "${lambwright.project}.env",
        ],
        REPL,
    )
    assert got.values == {"A": "1", "B": "2", "C": "3"}


@pytest.mark.parametrize("placeholder", ["${env.HOME}", "${terraform.thing}"])
def test_env_or_lookup_placeholder_in_path_is_an_error(
    tmp_path: Path, placeholder: str
) -> None:
    with pytest.raises(ConfigurationError):
        EnvFileLayers(tmp_path).load([f"{placeholder}.env"], REPL)


def test_missing_file_raises_naming_the_path(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match=r"nope\.env"):
        EnvFileLayers(tmp_path).load(["nope.env"], REPL)


def test_empty_list_gives_empty_values(tmp_path: Path) -> None:
    got = EnvFileLayers(tmp_path).load([], REPL)
    assert got.values == {}
    assert got.origin == {}


def test_parse_matches_existing_rules(tmp_path: Path) -> None:
    (tmp_path / "e.env").write_text(
        "# comment\n\n  A = 1 \nB=x=y\nnoequals\n  # indented comment\nC=\n"
    )
    got = EnvFileLayers(tmp_path).load(["e.env"], REPL)
    assert got.values == {"A": "1", "B": "x=y", "C": ""}


def test_repr_hides_values() -> None:
    secret = EnvValues({"K": "s3cr3t-value"}, {"K": "f.env"})
    assert "s3cr3t-value" not in repr(secret)


# --- redaction --------------------------------------------------------------

ESCAPABLE = 'pa"ss\\wörd\nline'


def test_redact_masks_each_value_and_its_escaped_forms() -> None:
    env = EnvValues({"A": ESCAPABLE, "B": "plain-value"}, {})
    text = f"{ESCAPABLE} {ESCAPABLE!r} {json.dumps(ESCAPABLE)} plain-value"
    masked = env.redact(text)
    assert masked == "*** '***' \"***\" ***"


def test_redact_never_masks_with_an_empty_value() -> None:
    env = EnvValues({"EMPTY": "", "A": "value-a"}, {})
    assert env.redact("text value-a") == "text ***"


def test_redact_masks_the_longest_value_first() -> None:
    env = EnvValues({"S": "abc", "L": "abcdef"}, {})
    assert env.redact("abcdef abc") == "*** ***"


# --- per-Function layering --------------------------------------------------

KMS = "arn:aws:kms:us-west-2:1:key/k"


def config(functions, env_files=(".env.test",), secrets=None):
    raw = {
        "project": "app",
        "image": "reg/app:1",
        "environments": {"test": {"profile": "p", "env_files": list(env_files)}},
        "functions": functions,
    }
    if secrets:
        raw["secrets"] = secrets
    return Config.model_validate(configured(raw))


def test_function_files_follow_the_environment_files(tmp_path: Path) -> None:
    (tmp_path / ".env.test").write_text("A=env\nB=env\n")
    (tmp_path / "a.env").write_text("B=a\n")
    cfg = config({"a": {"env_files": ["a.env"]}, "b": {}})
    layers = FunctionEnvValues(cfg, "test", "1.0", tmp_path)
    assert layers.for_function("a").values == {"A": "env", "B": "a"}
    assert layers.for_function("b").values == {"A": "env", "B": "env"}
    assert layers.for_function(None).values == {"A": "env", "B": "env"}


def test_function_placeholder_in_environment_file_path(tmp_path: Path) -> None:
    (tmp_path / "a.env").write_text("K=a\n")
    cfg = config({"a": {}}, env_files=["${lambwright.function}.env"])
    layers = FunctionEnvValues(cfg, "test", "1.0", tmp_path)
    assert layers.for_function("a").values == {"K": "a"}


def test_files_are_read_once_per_function(tmp_path: Path) -> None:
    (tmp_path / ".env.test").write_text("A=1\n")
    layers = FunctionEnvValues(config({"a": {}}), "test", "1.0", tmp_path)
    first = layers.for_function("a")
    (tmp_path / ".env.test").unlink()
    assert layers.for_function("a") is first


def test_for_secrets_takes_project_values_from_the_environment_layer(
    tmp_path: Path,
) -> None:
    (tmp_path / ".env.test").write_text("S=env\nT=env\n")
    (tmp_path / "a.env").write_text("S=a\nT=a\n")
    cfg = config(
        {"a": {"env_files": "a.env", "secrets": {"T": "${env.T}"}}},
        secrets={"default_kms_key_arn": KMS, "S": "${env.S}"},
    )
    layers = FunctionEnvValues(cfg, "test", "1.0", tmp_path)
    project = SecretSpec(
        name="S", scope="project", path="/app/test/S", kms_key_arn=KMS, env_key="S"
    )
    own = SecretSpec(
        name="T", scope="function", path="/app/test/a/T", kms_key_arn=KMS, env_key="T"
    )
    got = layers.for_secrets({"a": [project, own]})
    assert got["/app/test/S"].values["S"] == "env"
    assert got["/app/test/a/T"].values["T"] == "a"


def test_layers_redact_the_union_of_every_loaded_value(tmp_path: Path) -> None:
    (tmp_path / ".env.test").write_text("E=env-value\n")
    (tmp_path / "a.env").write_text("K=abc\n")
    (tmp_path / "b.env").write_text("K=abcdef\n")
    uses = {"environment": {"E": "${env.E}", "K": "${env.K}"}}
    cfg = config(
        {"a": {"env_files": "a.env", **uses}, "b": {"env_files": "b.env", **uses}}
    )
    layers = FunctionEnvValues(cfg, "test", "1.0", tmp_path)
    assert layers.redact("abcdef") == "abcdef"  # nothing loaded yet
    layers.for_function("a")
    layers.for_function("b")
    assert layers.redact("env-value abcdef abc") == "*** *** ***"


def test_env_values_is_its_own_source() -> None:
    env = EnvValues({"A": "1"}, {})
    assert env.for_function("x") is env
    assert env.for_function(None) is env


def test_consumed_keys_are_every_env_reference_in_the_file() -> None:
    cfg = Config.model_validate(
        configured(
            {
                "project": "app",
                "image": "reg/app:${env.TAG}",
                "environments": {"test": {"profile": "p"}},
                "secrets": {"default_kms_key_arn": KMS, "S": "${env.SECRET}"},
                "functions": {
                    "a": {
                        "environment": {"X": "${env.X}-${env.Y}"},
                        "secrets": {"T": "${env.FN_SECRET}"},
                        "per_environment_overrides": {
                            "test": {"description": "${env.DESC}"}
                        },
                    }
                },
            }
        )
    )
    assert consumed_keys(cfg) == {"TAG", "SECRET", "X", "Y", "FN_SECRET", "DESC"}


def test_unreferenced_short_values_are_never_masked(tmp_path: Path) -> None:
    (tmp_path / ".env.test").write_text("DEBUG=1\nFLAG=true\nREGION=us-west-2\n")
    layers = FunctionEnvValues(config({"a": {}}), "test", "1.0", tmp_path)
    layers.for_function("a")
    text = 'live=2 routing={"3": 0.1} flag=true region us-west-2'
    assert layers.redact(text) == text


def test_a_consumed_short_secret_is_still_masked(tmp_path: Path) -> None:
    """Positive control: a consumed value is masked however short it is."""
    (tmp_path / ".env.test").write_text("PIN=42\nDEBUG=1\n")
    cfg = config({"a": {}}, secrets={"default_kms_key_arn": KMS, "P": "${env.PIN}"})
    layers = FunctionEnvValues(cfg, "test", "1.0", tmp_path)
    layers.for_function("a")
    assert layers.redact("pin 42 debug 1") == "pin *** debug 1"


def test_non_utf8_file_names_the_file_and_none_of_its_bytes(tmp_path: Path) -> None:
    (tmp_path / "e.env").write_bytes(b"DB_PW=p\xe9ssw0rd\n")
    with pytest.raises(ConfigurationError) as info:
        EnvFileLayers(tmp_path).load(["e.env"], REPL)
    message = str(info.value)
    assert "e.env" in message
    assert "UTF-8" in message
    for leak in ("0xe9", "\\xe9", "\xe9", "ssw0rd", "position"):
        assert leak not in message
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__


def test_files_are_read_as_utf8_whatever_the_locale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The encoding is named, never left to the locale."""
    (tmp_path / "e.env").write_bytes("K=caf\u00e9\n".encode())
    asked: list[str | None] = []
    real = Path.read_text

    def spy(self: Path, encoding: str | None = None, **kwargs: object) -> str:
        asked.append(encoding)
        return real(self, encoding=encoding, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", spy)
    assert EnvFileLayers(tmp_path).load(["e.env"], REPL).values == {"K": "caf\u00e9"}
    assert asked == ["utf-8"]
