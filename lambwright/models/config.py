"""
Models for ``lambwright.yml``.

``FunctionSpec`` is one Function's configuration for one Environment, after
``${...}`` replacement and per-Environment overrides.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

#: A secret value must be exactly one ``${env.NAME}`` reference.
_ENV_REFERENCE = re.compile(r"\$\{env\.[A-Za-z_][A-Za-z0-9_]*\}")
#: Secret names are UPPER_SNAKE and double as environment variable names.
_SECRET_NAME = re.compile(r"[A-Z][A-Z0-9_]*")


def _string_to_list(value: Any) -> Any:
    """
    Accept a single string where a list of strings is expected.

    Args:
        value: The configured value.

    Returns:
        A one-item list for a string, otherwise the value unchanged.

    """
    return [value] if isinstance(value, str) else value


class EnvironmentSpec(BaseModel):
    """Where one Environment lives."""

    model_config = ConfigDict(extra="forbid")

    #: AWS profile for this Environment.
    profile: str
    #: AWS region.
    region: str = "us-west-2"
    #: Env file layers applied to every Function in this Environment.
    env_files: list[str] = Field(default_factory=list)

    #: Accept a single path as a one-item list.
    _env_files_list = field_validator("env_files", mode="before")(_string_to_list)


class SecretEntry(BaseModel):
    """One secret: a reference to a local value, and an optional KMS key."""

    #: Pydantic settings; never echo rejected input, which may be a literal secret.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    #: Exactly one ``${env.NAME}`` reference.
    value: str
    #: KMS key for this secret, overriding the block default.
    kms_key_arn: str | None = None

    @field_validator("value")
    @classmethod
    def _value_is_single_env_reference(cls, value: str) -> str:
        """
        Require the value to be exactly one ``${env.NAME}`` reference.

        Args:
            value: The configured value.

        Returns:
            The unchanged value.

        Raises:
            ValueError: If the value is a literal or mixed; the message never
                includes the value.

        """
        if not _ENV_REFERENCE.fullmatch(value):
            msg = "secret value must be exactly one ${env.NAME} reference"
            raise ValueError(msg)
        return value


class SecretsBlock(BaseModel):
    """A ``secrets:`` mapping: ``default_kms_key_arn`` plus secret entries."""

    #: Pydantic settings.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    #: KMS key used by entries without their own ``kms_key_arn``.
    default_kms_key_arn: str | None = None
    #: Secrets keyed by UPPER_SNAKE name.
    entries: dict[str, SecretEntry] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _lift_default_and_entries(cls, data: Any) -> Any:
        """
        Build the block from the flat YAML mapping.

        Args:
            data: The raw mapping.

        Returns:
            ``default_kms_key_arn`` lifted out and the rest as ``entries``, with a
            bare string turned into ``{"value": ...}``; other input unchanged.

        """
        if not isinstance(data, dict):
            return data
        rest = {k: v for k, v in data.items() if k != "default_kms_key_arn"}
        entries = {
            k: {"value": v} if isinstance(v, str) else v for k, v in rest.items()
        }
        return {
            "default_kms_key_arn": data.get("default_kms_key_arn"),
            "entries": entries,
        }

    @field_validator("entries")
    @classmethod
    def _names_are_upper_snake(
        cls, value: dict[str, SecretEntry]
    ) -> dict[str, SecretEntry]:
        """
        Require at least one entry and UPPER_SNAKE names.

        Args:
            value: The parsed entries.

        Returns:
            The unchanged entries.

        Raises:
            ValueError: If there are no entries or a name is not UPPER_SNAKE.

        """
        if not value:
            msg = "secrets must declare at least one secret"
            raise ValueError(msg)
        for name in value:
            if not _SECRET_NAME.fullmatch(name):
                msg = f"secret name {name!r} must be UPPER_SNAKE"
                raise ValueError(msg)
        return value


def _no_secrets() -> SecretsBlock:
    """
    Return the block used when ``secrets:`` is absent.

    Returns:
        A block with no entries, built without validation.

    """
    return SecretsBlock.model_construct(default_kms_key_arn=None, entries={})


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

    # The root model's setting governs nested errors; secrets must not be echoed.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    project: str
    #: Image reference; ``${version}`` is replaced.  Must have a tag.
    image: str
    #: Optional Terraform statefile for ``${terraform.NAME}`` values.
    terraform: TerraformConfig | None = None
    environments: dict[str, EnvironmentSpec]
    functions: dict[str, FunctionConfig]
    #: Project-scope secrets.
    secrets: SecretsBlock = Field(default_factory=_no_secrets)


class SecretSpec(BaseModel):
    """One secret for one Function and Environment, ready to apply."""

    #: Pydantic settings.
    model_config = ConfigDict(frozen=True)

    #: The last part of ``path``; also the injected environment variable name.
    name: str
    #: ``project`` (one Parameter for every Function) or ``function``.
    scope: Literal["project", "function"]
    #: SSM Parameter Store path.
    path: str
    #: The KMS key that encrypts the Parameter.
    kms_key_arn: str
    #: Environment key in the local env source that supplies the value.
    env_key: str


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
