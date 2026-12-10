"""Models for Functions: as written in the file, and as resolved for one Environment."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from lambwright.models.placeholders import Templated
from lambwright.models.secrets import SecretsBlock, SecretSpec, _no_secrets
from lambwright.models.validators import _string_to_list


class FunctionSettings(BaseModel):
    """
    The settings a Function and its per-Environment overrides share.

    Each typed field takes a literal (validated at load) or a ``${...}``
    placeholder (validated after substitution).  Bounds sit inside the literal
    branch of the union.
    """

    #: Pydantic settings.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    #: Free text; a literal ``null`` is accepted.
    description: Templated[str] | None = None
    #: The Lambda handler, as the full dotted path (``myapp.functions.hello.handler``).
    handler: Templated[str] | None = None
    #: Memory in MB.
    memory: Templated[Annotated[int, Field(ge=128, le=10240)]] | None = None
    #: Timeout in seconds.
    timeout: Templated[Annotated[int, Field(ge=1, le=900)]] | None = None
    #: Ephemeral storage in MB.
    ephemeral_storage: Templated[Annotated[int, Field(ge=512, le=10240)]] | None = None


class FunctionOverride(FunctionSettings):
    """Per-Environment overrides of a Function's settings; every field is optional."""

    #: Pydantic settings; never echo input values in validation errors.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    #: A literal ``KEY: ~`` removes that variable when merged.
    environment: Templated[dict[str, str | None]] | None = None


class FunctionConfig(FunctionSettings):
    """One Function as written in the file."""

    #: Pydantic settings.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    #: The Lambda handler, required and non-empty.
    handler: Templated[Annotated[str, Field(min_length=1)]]  # type: ignore[assignment]
    #: Memory in MB; defaults to 256.
    memory: Templated[Annotated[int, Field(ge=128, le=10240)]] = 256  # type: ignore[assignment]
    #: Timeout in seconds; defaults to 30.
    timeout: Templated[Annotated[int, Field(ge=1, le=900)]] = 30  # type: ignore[assignment]
    #: Ephemeral storage in MB; defaults to 512.
    ephemeral_storage: Templated[Annotated[int, Field(ge=512, le=10240)]] = 512  # type: ignore[assignment]
    #: Environment variables; a literal ``null`` is rejected.
    environment: Templated[dict[str, str]] = Field(default_factory=dict)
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
