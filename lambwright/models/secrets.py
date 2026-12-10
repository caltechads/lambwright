"""Models for secrets: as written in the file, and as resolved for one Function."""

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

from lambwright.models.placeholders import PLACEHOLDER

#: A secret value must be exactly one ``${env.NAME}`` reference.
_ENV_REFERENCE = re.compile(r"\$\{env\.[A-Za-z_][A-Za-z0-9_]*\}")
#: Secret names are UPPER_SNAKE and double as environment variable names.
_SECRET_NAME = re.compile(r"[A-Z][A-Z0-9_]*")


class SecretEntry(BaseModel):
    """One secret: a reference to a local value, and an optional KMS key."""

    #: Pydantic settings; never echo rejected input, which may be a literal secret.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    #: Exactly one ``${env.NAME}`` reference.
    value: str = Field(
        description=(
            "Where the secret's value comes from: exactly one ``${env.NAME}`` "
            "reference to a value in the Env files. A literal value is rejected."
        )
    )
    #: KMS key for this secret, overriding the block default.
    kms_key_arn: str | None = Field(
        default=None,
        description=(
            "The KMS key that encrypts this secret, overriding the block's "
            "``default_kms_key_arn``."
        ),
    )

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
    default_kms_key_arn: str | None = Field(
        default=None,
        description=(
            "The KMS key used by every secret in the block that has no "
            "``kms_key_arn`` of its own."
        ),
    )
    #: Secrets keyed by UPPER_SNAKE name.
    entries: dict[str, SecretEntry] = Field(
        default_factory=dict,
        description=(
            "The secrets, keyed by UPPER_SNAKE name. In the file they sit directly "
            "in the ``secrets:`` mapping beside ``default_kms_key_arn``; a bare "
            "``${env.NAME}`` string is the same as ``{value: ${env.NAME}}``. A "
            "block that is present must declare at least one."
        ),
    )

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
            ValueError: If there are no entries, a name holds a placeholder, or
                a name is not UPPER_SNAKE.

        """
        if not value:
            msg = "secrets must declare at least one secret"
            raise ValueError(msg)
        for name in value:
            if PLACEHOLDER.search(name):
                msg = (
                    "a key in secrets must not contain a placeholder: "
                    "this value is needed before the Terraform state can be read"
                )
                raise ValueError(msg)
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


class SecretSpec(BaseModel):
    """One secret for one Function and Environment, ready to apply."""

    #: Pydantic settings.
    model_config = ConfigDict(frozen=True)

    #: The last part of ``path``; also the injected environment variable name.
    name: str = Field(
        description="The secret's name, also the injected environment variable name."
    )
    #: ``project`` (one Parameter for every Function) or ``function``.
    scope: Literal["project", "function"] = Field(
        description=(
            "``project`` for one Parameter shared by every Function, else ``function``."
        )
    )
    #: SSM Parameter Store path.
    path: str = Field(description="The SSM Parameter Store path of the Parameter.")
    #: The KMS key that encrypts the Parameter.
    kms_key_arn: str = Field(
        description="The ARN of the KMS key that encrypts the Parameter."
    )
    #: Environment key in the local env source that supplies the value.
    env_key: str = Field(
        description="The key in the local Env files that supplies the secret's value."
    )
