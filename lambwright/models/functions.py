"""Models for Functions: as written in the file, and as resolved for one Environment."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from lambwright.models.secrets import SecretsBlock, SecretSpec, _no_secrets
from lambwright.models.validators import _string_to_list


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

    #: Pydantic settings.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    #: The Lambda handler, as the full dotted path (``myapp.functions.hello.handler``).
    handler: str = Field(min_length=1)
    memory: int = Field(default=256, ge=128, le=10240)
    timeout: int = Field(default=30, ge=1, le=900)
    ephemeral_storage: int = Field(default=512, ge=512, le=10240)
    environment: dict[str, str] = Field(default_factory=dict)
    #: Env file layers for this Function.
    env_files: list[str] = Field(default_factory=list)
    #: This Function's secrets.
    secrets: SecretsBlock = Field(default_factory=_no_secrets)
    #: Per-Environment overrides, keyed by Environment name.
    per_environment_overrides: dict[str, FunctionOverride] = Field(default_factory=dict)

    #: Accept a single path as a one-item list.
    _env_files_list = field_validator("env_files", mode="before")(_string_to_list)


class FunctionSpec(BaseModel):
    """One Function for one Environment, ready to apply."""

    name: str
    #: The Lambda function name: ``<project>-<function>-<environment>``.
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
    #: The Secrets this Function gets, each injected as ``ssm:<path>``.
    secrets: list[SecretSpec] = Field(default_factory=list)

    def settings(self) -> dict[str, Any]:
        """
        Return the fields that make up the Function's configuration.

        Returns:
            Configuration values, without the image or the Secrets (those are
            not Lambda configuration).

        """
        return self.model_dump(exclude={"name", "function_name", "image", "secrets"})
