"""Models for Functions: as written in the file, and as resolved for one Environment."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from lambwright.models.placeholders import Templated
from lambwright.models.secrets import SecretsBlock, SecretSpec, _no_secrets
from lambwright.models.validators import _string_to_list
from lambwright.models.vpc import VpcOverride, VpcSettings, VpcSpec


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
    description: Templated[str] | None = Field(
        default=None,
        description=(
            "The Lambda function's description. Accepts a ``${...}`` placeholder; "
            "a Function that sets none gets its own name."
        ),
    )
    #: The Lambda handler, as the full dotted path (``myapp.functions.hello.handler``).
    handler: Templated[str] | None = Field(
        default=None,
        description=(
            "The Lambda handler as a full dotted path, such as "
            "``myapp.functions.hello.handler``. Accepts a ``${...}`` placeholder."
        ),
    )
    #: Memory in MB.
    memory: Templated[Annotated[int, Field(ge=128, le=10240)]] | None = Field(
        default=None,
        description=(
            "Memory in MB, from 128 to 10240. Accepts a ``${...}`` placeholder "
            "that resolves to such a number."
        ),
    )
    #: Timeout in seconds.
    timeout: Templated[Annotated[int, Field(ge=1, le=900)]] | None = Field(
        default=None,
        description=(
            "Timeout in seconds, from 1 to 900. Accepts a ``${...}`` placeholder "
            "that resolves to such a number."
        ),
    )
    #: Ephemeral storage in MB.
    ephemeral_storage: Templated[Annotated[int, Field(ge=512, le=10240)]] | None = (
        Field(
            default=None,
            description=(
                "Ephemeral storage (``/tmp``) in MB, from 512 to 10240. Accepts a "
                "``${...}`` placeholder that resolves to such a number."
            ),
        )
    )


class FunctionOverride(FunctionSettings):
    """Per-Environment overrides of a Function's settings; every field is optional."""

    #: Pydantic settings; never echo input values in validation errors.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    #: A literal ``KEY: ~`` removes that variable when merged.
    environment: Templated[dict[str, str | None]] | None = Field(
        default=None,
        description=(
            "Environment variables to add to or change in the Function's own for "
            "this Environment. A value of ``null`` removes that variable. Accepts "
            "a ``${...}`` placeholder for the whole mapping."
        ),
    )
    #: Keys of the ``vpc:`` block to change for this Environment.
    vpc: VpcOverride | None = Field(
        default=None,
        description=(
            "Keys of the Function's ``vpc:`` block to change in this Environment. "
            "Allowed only when the Function has a ``vpc:`` block."
        ),
    )


class FunctionConfig(FunctionSettings):
    """One Function as written in the file."""

    #: Pydantic settings.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    #: The Lambda handler, required and non-empty.
    handler: Templated[Annotated[str, Field(min_length=1)]] = Field(  # type: ignore[assignment]
        description=(
            "The Lambda handler as a full dotted path, such as "
            "``myapp.functions.hello.handler``. Required, and not empty. Accepts "
            "a ``${...}`` placeholder."
        )
    )
    #: Memory in MB; defaults to 256.
    memory: Templated[Annotated[int, Field(ge=128, le=10240)]] = Field(  # type: ignore[assignment]
        default=256,
        description=(
            "Memory in MB, from 128 to 10240. Accepts a ``${...}`` placeholder "
            "that resolves to such a number."
        ),
    )
    #: Timeout in seconds; defaults to 30.
    timeout: Templated[Annotated[int, Field(ge=1, le=900)]] = Field(  # type: ignore[assignment]
        default=30,
        description=(
            "Timeout in seconds, from 1 to 900. Accepts a ``${...}`` placeholder "
            "that resolves to such a number."
        ),
    )
    #: Ephemeral storage in MB; defaults to 512.
    ephemeral_storage: Templated[Annotated[int, Field(ge=512, le=10240)]] = Field(  # type: ignore[assignment]
        default=512,
        description=(
            "Ephemeral storage (``/tmp``) in MB, from 512 to 10240. Accepts a "
            "``${...}`` placeholder that resolves to such a number."
        ),
    )
    #: Environment variables; a literal ``null`` is rejected.
    environment: Templated[dict[str, str]] = Field(
        default_factory=dict,
        description=(
            "Environment variables of the Function, a mapping of strings; a "
            "``null`` value is an error. A name that is also the name of a Secret "
            "that applies to the Function is an error. Accepts a ``${...}`` "
            "placeholder for the whole mapping."
        ),
    )
    #: Env file layers for this Function.
    env_files: list[str] = Field(
        default_factory=list,
        description=(
            "Env files applied to this Function alone, after those of its "
            "Environment. A single string is one file. Only ``${lambwright.*}`` "
            "placeholders are allowed in a path."
        ),
    )
    #: This Function's secrets.
    secrets: SecretsBlock = Field(
        default_factory=_no_secrets,
        description="The Secrets for this Function alone.",
    )
    #: The VPC binding; absent means the Function is not in a VPC.
    vpc: VpcSettings | None = Field(
        default=None,
        description=(
            "Attach the Function to a VPC: ``subnets`` and ``security_groups``. "
            "Without it the Function has no VPC binding in any Environment."
        ),
    )
    #: Per-Environment overrides, keyed by Environment name.
    per_environment_overrides: dict[str, FunctionOverride] = Field(
        default_factory=dict,
        description=(
            "Settings that differ for one Environment, keyed by Environment name. "
            "It takes Function settings such as ``memory`` and ``environment``, "
            "not ``env_files`` or ``secrets``."
        ),
    )

    #: Accept a single path as a one-item list.
    _env_files_list = field_validator("env_files", mode="before")(_string_to_list)

    @model_validator(mode="after")
    def _vpc_override_needs_block(self) -> FunctionConfig:
        """
        Refuse an override ``vpc`` on a Function that has no ``vpc:`` block.

        Raises:
            ValueError: If an override sets ``vpc`` and the Function has none.

        Returns:
            The unchanged model.

        """
        if self.vpc is None:
            for env, override in self.per_environment_overrides.items():
                if override.vpc is not None:
                    msg = (
                        f"per_environment_overrides.{env}.vpc: this Function has "
                        "no vpc: block; a Function is bound in every Environment "
                        "or in none"
                    )
                    raise ValueError(msg)
        return self


class FunctionSpec(BaseModel):
    """One Function for one Environment, ready to apply."""

    #: The Function's name as written in the file.
    name: str = Field(description="The Function's name as written in the file.")
    #: The Lambda function name: ``<project>-<function>-<environment>``.
    function_name: str = Field(
        description="The Lambda function name: ``<project>-<function>-<environment>``."
    )
    #: Hidden from ``repr`` so a stray repr cannot show a resolved Lookup value.
    image: str = Field(
        repr=False, description="The container Image the Function runs, with its tag."
    )
    #: The Image command: the handler.
    command: list[str] = Field(
        description="The Lambda handler as the Image command (one item)."
    )
    #: The Lambda function's description.
    description: str = Field(description="The Lambda function's description.")
    #: Memory in MB.
    memory: int = Field(description="Memory in MB.")
    #: Timeout in seconds.
    timeout: int = Field(description="Timeout in seconds.")
    #: Ephemeral storage in MB.
    ephemeral_storage: int = Field(description="Ephemeral storage in MB.")
    #: The resolved VPC binding; ``None`` when the Function has none.
    vpc: VpcSpec | None = Field(
        default=None, description="The resolved VPC binding, or none."
    )
    #: Hidden from ``repr`` so a stray repr cannot show a resolved Lookup value.
    environment: dict[str, str] = Field(
        repr=False,
        description="The environment variables of the Lambda function, fully resolved.",
    )
    #: The Secrets this Function gets, each injected as ``ssm:<path>``.
    secrets: list[SecretSpec] = Field(
        default_factory=list,
        description="The Secrets the Function gets, in the order they are injected.",
    )

    def settings(self) -> dict[str, Any]:
        """
        Return the fields that make up the Function's configuration.

        Returns:
            Configuration values, without the image or the Secrets (those are
            not Lambda configuration).

        """
        return self.model_dump(exclude={"name", "function_name", "image", "secrets"})
