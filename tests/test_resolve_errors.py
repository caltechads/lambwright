"""Validation errors name the field and the placeholder, never the value."""

from __future__ import annotations

import pytest
import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from lambwright.exc import ConfigurationError
from lambwright.models.config import Config
from lambwright.models.functions import FunctionConfig
from lambwright.models.placeholders import Templated
from lambwright.services.config_loader import load_config
from lambwright.services.function_settings import FunctionSettingsResolver
from lambwright.services.placeholders import PlaceholderResolver
from lambwright.services.resolve_errors import ResolveErrorReport
from tests.fakes import configured

SENTINEL = "SENTINEL-s3cr3t-77"


def _config(fn):
    raw = {
        "project": "app",
        "image": "reg/app:1",
        "environments": {"prod": {"profile": "p", "region": "us-east-1"}},
        "functions": {"hello": fn},
    }
    return Config.model_validate(configured(raw))


def _resolve_error(fn, values):
    resolver = FunctionSettingsResolver(_config(fn), "prod", PlaceholderResolver(None))
    with pytest.raises(ConfigurationError) as caught:
        resolver.resolve("hello", values)
    return str(caught.value)


def test_env_text_in_memory_names_the_field_and_the_placeholder():
    text = _resolve_error({"memory": "${env.MEMORY}"}, {"env.MEMORY": "abc"})
    assert text == (
        "functions.hello.memory: expected an integer, got text, from ${env.MEMORY}"
    )


def test_placeholder_in_an_override_reports_the_override_path():
    fn = {"per_environment_overrides": {"prod": {"memory": "${env.MEMORY}"}}}
    text = _resolve_error(fn, {"env.MEMORY": "abc"})
    assert text == (
        "functions.hello.per_environment_overrides.prod.memory: "
        "expected an integer, got text, from ${env.MEMORY}"
    )
    assert "abc" not in text


def test_out_of_range_env_value_reports_the_bound_not_the_value():
    text = _resolve_error({"memory": "${env.MEMORY}"}, {"env.MEMORY": "99999"})
    assert text == "functions.hello.memory: at most 10240, from ${env.MEMORY}"


def test_literal_override_out_of_range_reports_the_bound_not_the_value():
    # The merged settings carry the override's literal; the override mapping
    # decides that the path is the override's.
    report = ResolveErrorReport("hello", {}, {"memory": 99999}, "prod")
    with pytest.raises(ValidationError) as caught:
        FunctionConfig.model_validate(
            {"handler": "h", "memory": 99999}, context={"resolved": True}
        )
    text = report.describe(caught.value)
    assert (
        text == "functions.hello.per_environment_overrides.prod.memory: at most 10240"
    )
    assert "99999" not in text


def test_low_value_reports_at_least():
    text = _resolve_error({"memory": "${env.MEMORY}"}, {"env.MEMORY": "64"})
    assert text == "functions.hello.memory: at least 128, from ${env.MEMORY}"


def test_two_bad_fields_give_two_lines():
    fn = {"memory": "${env.MEMORY}", "timeout": "${env.TIMEOUT}"}
    text = _resolve_error(fn, {"env.MEMORY": "abc", "env.TIMEOUT": "xyz"})
    assert text.splitlines() == [
        "functions.hello.memory: expected an integer, got text, from ${env.MEMORY}",
        "functions.hello.timeout: expected an integer, got text, from ${env.TIMEOUT}",
    ]


def test_composite_placeholder_names_the_first():
    text = _resolve_error({"memory": "${env.A}${env.B}"}, {"env.A": "1", "env.B": "x"})
    assert (
        text == "functions.hello.memory: expected an integer, got text, from ${env.A}"
    )


class _Required(BaseModel):
    """A throwaway model with a required templated field."""

    model_config = ConfigDict(hide_input_in_errors=True)

    name: Templated[str]
    items: Templated[list[str]] = []


def test_required_field_dropped_by_a_terraform_null_names_the_placeholder():
    with pytest.raises(ValidationError) as caught:
        _Required.model_validate({}, context={"resolved": True})
    report = ResolveErrorReport(
        "hello", {"functions.hello.name": "${terraform.x}"}, None, None
    )
    assert report.describe(caught.value) == (
        "functions.hello.name: required, but ${terraform.x} is null"
    )


def test_sensitive_list_failing_list_of_strings_never_prints_its_leaves():
    with pytest.raises(ValidationError) as caught:
        _Required.model_validate(
            {"name": "n", "items": [[SENTINEL], 98765]}, context={"resolved": True}
        )
    report = ResolveErrorReport(
        "hello", {"functions.hello.items": "${terraform.sgs}"}, None, None
    )
    text = report.describe(caught.value)
    assert text == (
        "functions.hello.items: expected a list of strings, from ${terraform.sgs}"
    )
    assert SENTINEL not in text
    assert "98765" not in text


def test_unknown_error_type_falls_back_to_a_generic_reason():
    class _Odd(BaseModel):
        model_config = ConfigDict(hide_input_in_errors=True)
        when: Templated[complex]

    with pytest.raises(ValidationError) as caught:
        _Odd.model_validate({"when": [SENTINEL]}, context={"resolved": True})
    text = ResolveErrorReport("hello", {}, None, None).describe(caught.value)
    assert text == "functions.hello.when: invalid value"


def test_load_config_out_of_range_memory_gives_one_line(tmp_path):
    raw = configured(
        {
            "project": "app",
            "image": "reg/app:1",
            "environments": {"prod": {"profile": "p"}},
            "functions": {"hello": {"memory": 99999}},
        }
    )
    path = tmp_path / "lambwright.yml"
    path.write_text(yaml.safe_dump(raw))
    with pytest.raises(ConfigurationError) as caught:
        load_config(path)
    text = str(caught.value)
    assert text == f"{path} is invalid: functions.hello.memory: at most 10240"
    assert "99999" not in text
    assert "Input should" not in text
    assert "\n" not in text


def test_load_config_literal_override_out_of_range_names_the_override(tmp_path):
    raw = configured(
        {
            "project": "app",
            "image": "reg/app:1",
            "environments": {"prod": {"profile": "p"}},
            "functions": {
                "hello": {"per_environment_overrides": {"prod": {"memory": 99999}}}
            },
        }
    )
    path = tmp_path / "lambwright.yml"
    path.write_text(yaml.safe_dump(raw))
    with pytest.raises(ConfigurationError) as caught:
        load_config(path)
    assert str(caught.value) == (
        f"{path} is invalid: "
        "functions.hello.per_environment_overrides.prod.memory: at most 10240"
    )


#: Files that reach each ``value_error`` site of lambwright's own validators
#: with the sentinel as the rejected value.
VALUE_ERROR_SITES = {
    "statefile": {"terraform": {"statefile": f"s3://{SENTINEL}"}},
    "secret-value": {
        "secrets": {"default_kms_key_arn": "arn:aws:kms:k", "TOKEN": SENTINEL}
    },
    "literal-guard": {
        "environments": {"prod": {"profile": f"{SENTINEL}${{terraform.x}}"}},
        "terraform": {"statefile": "s3://b/k"},
    },
    "placeholder-branch": {"functions": {"hello": {"memory": SENTINEL}}},
}


@pytest.mark.parametrize("site", sorted(VALUE_ERROR_SITES))
def test_own_validators_never_echo_the_rejected_value(tmp_path, site):
    raw = {
        "project": "app",
        "image": "reg/app:1",
        "environments": {"prod": {"profile": "p"}},
        "functions": {"hello": {}},
        **VALUE_ERROR_SITES[site],
    }
    path = tmp_path / "lambwright.yml"
    path.write_text(yaml.safe_dump(configured(raw)))
    with pytest.raises(ConfigurationError) as caught:
        load_config(path)
    assert SENTINEL not in str(caught.value)


def test_bad_statefile_names_what_was_expected(tmp_path):
    raw = configured(
        {
            "project": "app",
            "image": "reg/app:1",
            "environments": {"prod": {"profile": "p"}},
            "functions": {"hello": {}},
            "terraform": {"statefile": f"s3://{SENTINEL}"},
        }
    )
    path = tmp_path / "lambwright.yml"
    path.write_text(yaml.safe_dump(raw))
    with pytest.raises(ConfigurationError) as caught:
        load_config(path)
    assert str(caught.value) == (
        f"{path} is invalid: terraform.statefile: "
        "statefile must be s3://<bucket>/<key> with a bucket and a key"
    )


def test_resolved_text_with_braces_is_not_echoed():
    text = _resolve_error({"memory": "${env.M}"}, {"env.M": f"{SENTINEL}${{x}}"})
    assert SENTINEL not in text
