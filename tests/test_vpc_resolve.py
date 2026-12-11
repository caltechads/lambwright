"""Resolving a Function's ``vpc:`` block per Environment."""

from __future__ import annotations

from typing import Any

import pytest

from lambwright.exc import ConfigurationError
from lambwright.models.config import Config
from lambwright.models.vpc import VpcSpec
from lambwright.services.config_loader import resolve
from lambwright.services.lookups import TerraformLookups
from tests.fakes import FakeStateGateway, configured

OUTPUTS: dict[str, dict] = {
    "subnets": {"value": ["subnet-a", "subnet-b"]},
    "security_groups": {"value": ["sg-a"]},
    "nothing": {"value": None},
    "empty": {"value": []},
}

OVERRIDE = "functions.hello.per_environment_overrides.test.vpc"


def spec_for(vpc: Any = None, override: Any = None) -> Any:
    """Resolve the one Function ``hello`` in ``test``; return its spec."""
    fn: dict[str, Any] = {}
    if vpc is not None:
        fn["vpc"] = vpc
    if override is not None:
        fn["per_environment_overrides"] = {"test": {"vpc": override}}
    cfg = Config.model_validate(
        configured(
            {
                "project": "app",
                "image": "reg/app:${version}",
                "environments": {"test": {"profile": "p", "region": "us-east-1"}},
                "terraform": {
                    "statefile": "s3://bkt/tf.tfstate",
                    "lookups": {name: name for name in OUTPUTS},
                },
                "functions": {"hello": fn},
            }
        )
    )
    lookups = TerraformLookups(cfg.terraform, FakeStateGateway(OUTPUTS))
    (spec,) = resolve(cfg, "test", "1.0.0", lookups=lookups)
    return spec


LITERAL = {"subnets": ["subnet-1"], "security_groups": ["sg-1", "sg-2"]}
FILLED = {
    "subnets": "${terraform.subnets}",
    "security_groups": "${terraform.security_groups}",
}


def test_literal_block_builds_the_spec() -> None:
    assert spec_for(LITERAL).vpc == VpcSpec(
        subnets=["subnet-1"], security_groups=["sg-1", "sg-2"]
    )


def test_no_block_means_no_vpc() -> None:
    assert spec_for().vpc is None


def test_placeholders_fill_the_lists() -> None:
    assert spec_for(FILLED).vpc == VpcSpec(
        subnets=["subnet-a", "subnet-b"], security_groups=["sg-a"]
    )


def test_override_replaces_only_the_keys_it_sets() -> None:
    vpc = spec_for(LITERAL, {"subnets": ["subnet-9"]}).vpc
    assert vpc == VpcSpec(subnets=["subnet-9"], security_groups=["sg-1", "sg-2"])


@pytest.mark.parametrize(
    "override", [{}, {"subnets": "${terraform.nothing}"}], ids=["empty", "null"]
)
def test_empty_or_null_override_changes_nothing(override: dict) -> None:
    assert spec_for(LITERAL, override).vpc == VpcSpec(**LITERAL)


def test_null_key_in_the_block_is_an_error_naming_the_placeholder() -> None:
    vpc = {**LITERAL, "subnets": "${terraform.nothing}"}
    with pytest.raises(ConfigurationError) as caught:
        spec_for(vpc)
    text = str(caught.value)
    assert "functions.hello.vpc.subnets" in text
    assert "${terraform.nothing}" in text


def test_empty_list_from_state_is_an_error() -> None:
    vpc = {**LITERAL, "subnets": "${terraform.empty}"}
    with pytest.raises(ConfigurationError) as caught:
        spec_for(vpc)
    assert (
        "functions.hello.vpc.subnets: at least 1 items, from ${terraform.empty}"
        in str(caught.value)
    )


def test_base_error_stays_under_the_block_when_override_sets_another_key() -> None:
    vpc = {**LITERAL, "subnets": "${terraform.empty}"}
    with pytest.raises(ConfigurationError) as caught:
        spec_for(vpc, {"security_groups": ["sg-9"]})
    text = str(caught.value)
    assert "functions.hello.vpc.subnets:" in text
    assert "per_environment_overrides" not in text


def test_override_error_is_reported_under_the_override() -> None:
    with pytest.raises(ConfigurationError) as caught:
        spec_for(LITERAL, {"subnets": "${terraform.empty}"})
    assert f"{OVERRIDE}.subnets: at least 1 items" in str(caught.value)


def test_no_error_text_holds_an_id() -> None:
    vpc = {"subnets": "${terraform.empty}", "security_groups": ["sg-secretish"]}
    with pytest.raises(ConfigurationError) as caught:
        spec_for(vpc, {"security_groups": "${terraform.empty}"})
    text = str(caught.value)
    assert "sg-secretish" not in text
    assert "subnet-" not in text
