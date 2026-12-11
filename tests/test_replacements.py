"""Tests for ``${lambwright.*}`` replacements."""

import pytest

from lambwright.exc import ConfigurationError
from lambwright.models.config import Config
from lambwright.services.config_loader import resolve
from lambwright.services.replacements import ReplacementValues
from tests.fakes import configured


def _config(image="reg/app:${lambwright.version}", fn_env=None, desc=None):
    return Config.model_validate(
        configured(
            {
                "project": "proj",
                "image": image,
                "environments": {"dev": {"profile": "p"}},
                "functions": {
                    "hello": {
                        "description": desc,
                        "environment": fn_env or {},
                    }
                },
            }
        )
    )


def test_project_environment_version_replaced():
    cfg = _config(
        fn_env={
            "A": "${lambwright.project}/${lambwright.environment}/${lambwright.version}"
        }
    )
    (spec,) = resolve(cfg, "dev", "1.2.3")
    assert spec.environment["A"] == "proj/dev/1.2.3"
    assert spec.image == "reg/app:1.2.3"


def test_function_replaced_only_inside_a_function():
    cfg = _config(desc="fn ${lambwright.function}")
    (spec,) = resolve(cfg, "dev", "1")
    assert spec.description == "fn hello"
    assert ReplacementValues("p", "e", "v").values("f")["lambwright.function"] == "f"
    assert "lambwright.function" not in ReplacementValues("p", "e", "v").values()


def test_function_at_top_level_errors():
    cfg = _config(image="reg/app:${lambwright.function}")
    with pytest.raises(ConfigurationError, match=r"lambwright\.function"):
        resolve(cfg, "dev", "1")


def test_unknown_lambwright_name_lists_known_names():
    cfg = _config(fn_env={"A": "${lambwright.bogus}"})
    with pytest.raises(ConfigurationError) as info:
        resolve(cfg, "dev", "1")
    for name in ("project", "environment", "version", "function"):
        assert name in str(info.value)


def test_bare_environment_and_version_still_work():
    cfg = _config(image="reg/app:${version}", fn_env={"A": "${environment}"})
    (spec,) = resolve(cfg, "dev", "9")
    assert spec.image == "reg/app:9"
    assert spec.environment["A"] == "dev"


def test_replacements_apply_to_image_and_function_environment():
    cfg = _config(
        image="reg/${lambwright.project}:${lambwright.environment}-${lambwright.version}",
        fn_env={"NAME": "${lambwright.function}"},
    )
    (spec,) = resolve(cfg, "dev", "2")
    assert spec.image == "reg/proj:dev-2"
    assert spec.environment["NAME"] == "hello"


def test_lookup_namespace_names_terraform():
    cfg = _config(fn_env={"A": "${lookup.x}"})
    with pytest.raises(ConfigurationError, match=r"\$\{terraform\.x\}"):
        resolve(cfg, "dev", "1")
