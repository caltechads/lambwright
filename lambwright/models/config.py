"""
Models for ``lambwright.yml``.

``FunctionSpec`` is one Function's configuration for one Environment, after
``${...}`` replacement and per-Environment overrides.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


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
    per_environment_overrides: dict[str, FunctionOverride] = Field(default_factory=dict)


class TerraformConfig(BaseModel):
    """Read-only access to one Terraform statefile, for ``${terraform.NAME}``."""

    model_config = ConfigDict(extra="forbid")

    #: ``s3://<bucket>/<key>``; ``${lambwright.*}`` is replaced.
    statefile: str
    #: AWS profile used to read the statefile.
    profile: str | None = None
    #: AWS region of the statefile bucket.
    region: str | None = None
    #: ``NAME`` used in ``${terraform.NAME}`` mapped to the output name in the state.
    lookups: dict[str, str] = Field(default_factory=dict)

    @field_validator("statefile")
    @classmethod
    def _statefile_is_s3_url(cls, value: str) -> str:
        """
        Require ``s3://<bucket>/<key>`` with a non-empty bucket and key.

        Args:
            value: The configured statefile URL.

        Returns:
            The unchanged URL.

        Raises:
            ValueError: If the URL is not ``s3://<bucket>/<key>``.

        """
        bucket, _, key = value.removeprefix("s3://").partition("/")
        if not value.startswith("s3://") or not bucket or not key:
            msg = f"statefile must be s3://<bucket>/<key>, got {value!r}"
            raise ValueError(msg)
        return value

    @field_validator("lookups")
    @classmethod
    def _lookup_names_are_identifiers(cls, value: dict[str, str]) -> dict[str, str]:
        """
        Require each lookup name to match ``[A-Za-z_][A-Za-z0-9_]*``.

        Args:
            value: The configured lookups.

        Returns:
            The unchanged lookups.

        Raises:
            ValueError: If a lookup name is not a plain identifier.

        """
        for name in value:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                msg = f"lookup name {name!r} must match [A-Za-z_][A-Za-z0-9_]*"
                raise ValueError(msg)
        return value


class Config(BaseModel):
    """The whole ``lambwright.yml``."""

    model_config = ConfigDict(extra="forbid")

    project: str
    #: Python package that holds ``functions/<name>.py``.
    package: str
    #: Image reference; ``${version}`` is replaced.  Must have a tag.
    image: str
    #: Optional Terraform statefile for ``${terraform.NAME}`` values.
    terraform: TerraformConfig | None = None
    environments: dict[str, EnvironmentSpec]
    functions: dict[str, FunctionConfig]


class FunctionSpec(BaseModel):
    """One Function for one Environment, ready to apply."""

    name: str
    #: The Lambda function name: ``<project>-<environment>-<name>`` unless overridden.
    function_name: str
    #: Hidden from ``repr`` so a stray repr cannot show a resolved Lookup value.
    image: str = Field(repr=False)
    command: list[str]
    description: str
    memory: int
    timeout: int
    ephemeral_storage: int
    #: Hidden from ``repr`` so a stray repr cannot show a resolved Lookup value.
    environment: dict[str, str] = Field(repr=False)

    def settings(self) -> dict[str, Any]:
        """
        Return the fields that make up the Function's configuration.

        Returns:
            Configuration values, without the image.

        """
        return self.model_dump(exclude={"name", "function_name", "image"})
