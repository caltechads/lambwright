"""Tests for the ``Templated[T]`` field type and placeholder helpers."""

from typing import Annotated

import pytest
from pydantic import BaseModel, Field, ValidationError

from lambwright.models.placeholders import (
    PLACEHOLDER,
    PlaceholderText,
    Templated,
    whole_terraform_ref,
)


class _Model(BaseModel):
    memory: Templated[Annotated[int, Field(ge=128, le=10240)]] = 256


class _StrModel(BaseModel):
    name: Templated[str] = "x"


@pytest.mark.parametrize("value", [256, "512", "256.0", "1_024", "${env.M}"])
def test_accepts(value):
    assert _Model(memory=value) is not None


@pytest.mark.parametrize("value", [99999, "abc"])
def test_rejects(value):
    with pytest.raises(ValidationError):
        _Model(memory=value)


def test_resolved_context_rejects_placeholder():
    with pytest.raises(ValidationError):
        _Model.model_validate({"memory": "${env.M}"}, context={"resolved": True})


def test_resolved_context_accepts_literal():
    model = _Model.model_validate({"memory": "512"}, context={"resolved": True})
    assert model.memory == 512


def test_unresolved_keeps_placeholder_text():
    assert _Model(memory="${env.M}").memory == "${env.M}"


def test_str_accepts_placeholder_even_resolved():
    model = _StrModel.model_validate({"name": "a ${x} b"}, context={"resolved": True})
    assert model.name == "a ${x} b"


def test_placeholder_text_type():
    assert PLACEHOLDER.search("${a.b}")
    assert PlaceholderText is not None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("${terraform.sgs}", "sgs"),
        (" ${terraform.sgs}", None),
        ("${terraform.sgs}\n", None),
        ("a${terraform.sgs}", None),
        ("${env.X}", None),
    ],
)
def test_whole_terraform_ref(text, expected):
    assert whole_terraform_ref(text) == expected


def test_json_schema_bounds_inside_integer_branch():
    schema = _Model.model_json_schema()["properties"]["memory"]
    branches = schema["anyOf"]
    ints = [b for b in branches if b.get("type") == "integer"]
    assert ints
    assert ints[0]["minimum"] == 128
    assert ints[0]["maximum"] == 10240
    assert "minimum" not in schema
