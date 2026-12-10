"""AWS Lambda function-name limits: 64 characters of ``[a-zA-Z0-9-_]``."""

from __future__ import annotations

import io

import pytest
import yaml
from rich.console import Console

from lambwright.cli import plan as plan_cli
from lambwright.cli import utils as cli_utils
from lambwright.cli.cli import cli
from lambwright.exc import ConfigurationError
from lambwright.models.config import Config
from lambwright.services.config_loader import resolve
from lambwright.services.function_names import (
    check_function_name,
    check_project_name,
    require_function_name,
)
from lambwright.services.validate_service import ValidateService
from tests.fakes import configured

ENVS = {"test": {"profile": "p", "region": "us-east-1"}}


def test_exactly_64_characters_passes():
    function = "f" * (64 - len("p--test"))
    assert len(f"p-{function}-test") == 64  # noqa: PLR2004
    assert check_function_name("p", function, "test") == []


def test_65_characters_fails_with_length_and_limit():
    function = "f" * (65 - len("p--test"))
    (problem,) = check_function_name("p", function, "test")
    assert "65" in problem
    assert "64" in problem
    assert f"function {function!r}" in problem
    assert f"p-{function}-test" in problem


@pytest.mark.parametrize("char", [" ", ".", "/", ":", "@", "é", "\n", "٣"])
def test_illegal_character_is_reported_with_its_part(char):
    (problem,) = check_function_name("proj", f"a{char}b", "test")
    assert repr(char) in problem
    assert "function name contains" in problem
    assert "letters, digits, hyphens and underscores" in problem
    (problem,) = check_function_name(f"a{char}b", "fn", "test")
    assert "project name contains" in problem
    (problem,) = check_function_name("proj", "fn", f"a{char}b")
    assert "environment name contains" in problem


def test_allowed_characters_pass():
    assert check_function_name("Ab9_x", "fn-Z_0", "T-1") == []


def test_leading_hyphen_in_a_part_is_legal():
    assert check_function_name("p", "-x", "t") == []


def test_each_distinct_illegal_character_listed_once_in_order():
    (problem,) = check_function_name("p", "a.b b.c/", "t")
    assert "'.', ' ', '/'" in problem
    assert problem.count("'.'") == 1


def test_length_and_characters_reported_together():
    problems = check_function_name("p", "a.b" + "f" * 70, "t")
    assert len(problems) == 2  # noqa: PLR2004
    assert any("AWS Lambda allows at most 64" in p for p in problems)
    assert any("'.'" in p for p in problems)


@pytest.mark.parametrize(
    ("args", "label"),
    [
        (("", "fn", "test"), "project"),
        (("p", "", "test"), "function"),
        (("p", "fn", ""), "environment"),
    ],
)
def test_empty_part_is_a_problem(args, label):
    (problem,) = check_function_name(*args)
    assert f"the {label} name is empty" in problem


def test_require_raises_with_all_problems_joined():
    with pytest.raises(ConfigurationError) as exc:
        require_function_name("p", "a b" + "f" * 70, "t")
    assert "at most 64" in str(exc.value)
    assert "' '" in str(exc.value)
    assert "; " in str(exc.value)


def make(functions, project="app"):
    return Config.model_validate(
        configured(
            {
                "project": project,
                "image": "reg/app:${version}",
                "environments": ENVS,
                "functions": {name: {} for name in functions},
            }
        )
    )


class Exploding:
    def __getattr__(self, name):
        raise AssertionError(f"touched {name}")


def test_resolve_raises_for_too_long_name_before_any_lookup_or_env_read():
    cfg = make(["f" * 70])
    with pytest.raises(ConfigurationError, match="at most 64"):
        resolve(cfg, "test", "1.0.0", Exploding(), Exploding())


def test_resolve_checks_only_selected_functions():
    cfg = make(["good", "x" * 70])
    specs = resolve(cfg, "test", "1.0.0", only=["good"])
    assert [s.name for s in specs] == ["good"]
    with pytest.raises(ConfigurationError):
        resolve(cfg, "test", "1.0.0", only=["x" * 70])


def test_validate_reports_an_error_for_each_bad_function():
    cfg = make(["a b", "c" * 70, "ok"])
    problems = ValidateService().check(cfg, "test", "1.0.0")
    errs = [p.message for p in problems if p.level == "error"]
    assert len(errs) == 2  # noqa: PLR2004
    assert "'a b'" in errs[0]
    assert "at most 64" in errs[1]


def test_validate_reports_each_function_even_when_resolve_would_stop():
    cfg = make(["a.b", "c:d"])
    errs = [p.message for p in ValidateService().check(cfg, "test", "1.0.0")]
    assert len(errs) == 2  # noqa: PLR2004


def test_cli_plan_exits_2_before_any_aws_call(runner, tmp_path, monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr(cli_utils, "stderr_console", Console(file=buf, width=10000))
    raw = {
        "project": "app",
        "image": "reg/app:${version}",
        "environments": {"test": {"profile": "p"}},
        "functions": {"f" * 70: {}},
    }
    (tmp_path / "lambwright.yml").write_text(yaml.safe_dump(configured(raw)))
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n')
    monkeypatch.setattr(plan_cli, "BotocraftGateway", lambda *a: Exploding())
    monkeypatch.setattr(plan_cli, "BotocraftEcrGateway", lambda *a: Exploding())
    result = runner.invoke(
        cli, ["plan", "test", "--config", str(tmp_path / "lambwright.yml")]
    )
    assert result.exit_code == 2  # noqa: PLR2004
    assert "at most 64" in result.output + buf.getvalue()


def test_project_name_of_20_characters_passes():
    assert check_project_name("a" * 20) == []
    assert check_project_name("my-app2") == []


def test_project_name_of_21_characters_fails_with_limit():
    (problem,) = check_project_name("a" * 21)
    assert "21" in problem
    assert "20" in problem


@pytest.mark.parametrize(
    "name", ["My-app", "my_app", "-app", "app-", "a--b", "", "a b"]
)
def test_project_name_rules(name):
    assert check_project_name(name)


def test_function_length_message_shows_the_arithmetic():
    (problem,) = check_function_name("proj", "f" * 60, "prod")
    assert "project 4 + function 60 + environment 4 + 2 hyphens" in problem
    assert "by at least 6" in problem


def test_resolve_rejects_a_bad_project_name_before_any_lookup():
    cfg = make(["api"], project="x" * 21)
    with pytest.raises(ConfigurationError, match="at most 20"):
        resolve(cfg, "test", "1.0.0", Exploding(), Exploding())
