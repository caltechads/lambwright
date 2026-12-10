"""
Models for ``lambwright.yml``.

``FunctionSpec`` is one Function's configuration for one Environment, after
``${...}`` replacement and per-Environment overrides.  The models live in
sibling modules by what they describe; every name is re-exported here.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lambwright.models.environments import EnvironmentSpec
from lambwright.models.functions import (
    FunctionConfig,
    FunctionOverride,
    FunctionSpec,
)
from lambwright.models.secrets import (
    SecretEntry,
    SecretsBlock,
    SecretSpec,
    _no_secrets,
)
from lambwright.models.literal_guard import LiteralPlaceholderGuard
from lambwright.models.terraform import TerraformConfig
from lambwright.models.validators import _string_to_list

__all__ = [
    "Config",
    "EnvironmentSpec",
    "FunctionConfig",
    "FunctionOverride",
    "FunctionSpec",
    "SecretEntry",
    "SecretSpec",
    "SecretsBlock",
    "TerraformConfig",
    "_no_secrets",
    "_string_to_list",
]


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

    @model_validator(mode="after")
    def _literals_where_state_is_not_yet_read(self) -> Config:
        """
        Refuse placeholders in values needed before the Terraform state is read.

        Returns:
            The unchanged config.

        """
        LiteralPlaceholderGuard(self).check()
        return self
