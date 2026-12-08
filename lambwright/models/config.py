"""
Models for ``lambwright.yml``.

``FunctionSpec`` is one Function's configuration for one Environment, after
``${...}`` replacement and per-Environment overrides.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class EnvironmentSpec(BaseModel):
    """Where one Environment lives."""

    model_config = ConfigDict(extra="forbid")

    #: AWS profile for this Environment.
    profile: str
    #: AWS region.
    region: str = "us-west-2"


class FunctionOverride(BaseModel):
    """Per-Environment overrides of a Function's settings."""

    model_config = ConfigDict(extra="forbid")

    description: str | None = None
    memory: int | None = Field(default=None, ge=128, le=10240)
    timeout: int | None = Field(default=None, ge=1, le=900)
    ephemeral_storage: int | None = Field(default=None, ge=512, le=10240)
    handler: str | None = None
    environment: dict[str, str] | None = None


class FunctionConfig(FunctionOverride):
    """One Function as written in the file."""

    memory: int = Field(default=256, ge=128, le=10240)
    timeout: int = Field(default=30, ge=1, le=900)
    ephemeral_storage: int = Field(default=512, ge=512, le=10240)
    environment: dict[str, str] = Field(default_factory=dict)
    #: Per-Environment overrides, keyed by Environment name.
    environments: dict[str, FunctionOverride] = Field(default_factory=dict)


class Config(BaseModel):
    """The whole ``lambwright.yml``."""

    model_config = ConfigDict(extra="forbid")

    project: str
    #: Python package that holds ``functions/<name>.py``.
    package: str
    #: Image reference; ``${version}`` is replaced.  Must have a tag.
    image: str
    environments: dict[str, EnvironmentSpec]
    functions: dict[str, FunctionConfig]


class FunctionSpec(BaseModel):
    """One Function for one Environment, ready to apply."""

    name: str
    #: The Lambda function name: ``<project>-<environment>-<name>`` unless overridden.
    function_name: str
    image: str
    command: list[str]
    description: str
    memory: int
    timeout: int
    ephemeral_storage: int
    environment: dict[str, str]

    def settings(self) -> dict[str, Any]:
        """
        Return the fields that make up the Function's configuration.

        Returns:
            Configuration values, without the image.

        """
        return self.model_dump(exclude={"name", "function_name", "image"})
