"""Tests for the ``lambwright schema`` command."""

from __future__ import annotations

import json

from lambwright.cli.cli import cli


def test_schema_prints_valid_json_with_project_and_functions(runner):
    """``schema`` prints parseable JSON Schema that describes project and functions."""
    result = runner.invoke(cli, ["schema"])

    assert result.exit_code == 0
    schema = json.loads(result.output)
    assert "project" in schema["properties"]
    assert "functions" in schema["properties"]


def test_schema_includes_terraform_block(runner):
    """``schema`` describes the optional terraform block."""
    result = runner.invoke(cli, ["schema"])

    assert result.exit_code == 0
    schema = json.loads(result.output)
    assert "terraform" in schema["properties"]


def test_schema_memory_is_bounded_integer_or_placeholder_string(runner):
    """``memory`` is an integer with bounds, or a string (a placeholder)."""
    schema = json.loads(runner.invoke(cli, ["schema"]).output)
    memory = schema["$defs"]["FunctionConfig"]["properties"]["memory"]
    branches = memory["anyOf"]
    integer = next(b for b in branches if b["type"] == "integer")
    assert (integer["minimum"], integer["maximum"]) == (128, 10240)
    assert any(b["type"] == "string" for b in branches)


def test_schema_describes_vpc_block(runner):
    """``vpc`` is on a Function; ``VpcSettings`` needs both keys and caps subnets."""
    schema = json.loads(runner.invoke(cli, ["schema"]).output)
    assert "vpc" in schema["$defs"]["FunctionConfig"]["properties"]
    settings = schema["$defs"]["VpcSettings"]
    assert settings["required"] == ["subnets", "security_groups"]
    array = next(
        b for b in settings["properties"]["subnets"]["anyOf"] if b["type"] == "array"
    )
    assert array["maxItems"] == 16
