"""Tests for the ``vpc:`` block models."""

from __future__ import annotations

import dataclasses

import pytest
from pydantic import ValidationError

from lambwright.models.functions import FunctionConfig
from lambwright.models.vpc import VpcBindingChange

GOOD = {"subnets": ["subnet-1"], "security_groups": ["sg-1"]}


def _config(vpc, **extra):
    return FunctionConfig(handler="a.b.c", vpc=vpc, **extra)


def test_valid_block_round_trips():
    assert _config(GOOD).vpc.subnets == ["subnet-1"]


def test_placeholder_accepted_for_each_key():
    cfg = _config({"subnets": "${terraform.subnets}", "security_groups": ["sg-1"]})
    assert cfg.vpc.subnets == "${terraform.subnets}"
    cfg = _config({"subnets": ["s"], "security_groups": "${terraform.sgs}"})
    assert cfg.vpc.security_groups == "${terraform.sgs}"


def test_no_block_is_none():
    assert _config(None).vpc is None
    assert FunctionConfig(handler="a.b.c").vpc is None


@pytest.mark.parametrize(
    "vpc",
    [
        {"subnets": ["s"]},
        {"subnets": [], "security_groups": ["g"]},
        {"subnets": [f"s{i}" for i in range(17)], "security_groups": ["g"]},
        {"subnets": ["s"], "security_groups": [f"g{i}" for i in range(6)]},
        {"subnets": [""], "security_groups": ["g"]},
        {"subnets": ["s", "s"], "security_groups": ["g"]},
        {"subnets": ["s"], "security_groups": ["g"], "ipv6": True},
    ],
)
def test_invalid_blocks_fail_under_vpc(vpc):
    with pytest.raises(ValidationError) as exc:
        _config(vpc)
    assert all(e["loc"][0] == "vpc" for e in exc.value.errors())


def test_placeholder_rejected_once_resolved():
    with pytest.raises(ValidationError):
        FunctionConfig.model_validate(
            {
                "handler": "a.b.c",
                "vpc": {"subnets": "${terraform.subnets}", "security_groups": ["g"]},
            },
            context={"resolved": True},
        )


def test_override_vpc_without_block_is_refused():
    with pytest.raises(ValidationError) as exc:
        FunctionConfig(
            handler="a.b.c",
            per_environment_overrides={"prod": {"vpc": {"subnets": ["subnet-2"]}}},
        )
    text = str(exc.value)
    assert "per_environment_overrides.prod.vpc" in text
    assert "bound in every Environment or in none" in text
    assert "subnet-2" not in text


def test_override_vpc_with_block_is_accepted():
    cfg = _config(
        GOOD,
        per_environment_overrides={
            "prod": {"vpc": {"subnets": ["subnet-2"]}},
            "dev": {"vpc": {}},
        },
    )
    assert cfg.per_environment_overrides["prod"].vpc.subnets == ["subnet-2"]


def test_binding_change_is_frozen():
    change = VpcBindingChange("binding", True)
    with pytest.raises(dataclasses.FrozenInstanceError):
        change.send = False  # type: ignore[misc]
