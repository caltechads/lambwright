"""Tests for layered Env files."""

from __future__ import annotations

from pathlib import Path

import pytest

from lambwright.exc import ConfigurationError
from lambwright.services.env_files import EnvFileLayers, EnvValues
from lambwright.services.replacements import ReplacementValues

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
