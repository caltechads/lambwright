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
from lambwright.models.literal_guard import LiteralPlaceholderGuard
from lambwright.models.secrets import (
    SecretEntry,
    SecretsBlock,
    SecretSpec,
    _no_secrets,
)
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

    #: The project name.
    project: str = Field(
        description=(
            "The project name: at most 20 characters, lowercase letters and digits "
            "in hyphen-separated words. It must be a literal, not a ``${...}`` "
            "placeholder."
        )
    )
    #: Image reference; ``${version}`` is replaced.  Must have a tag.
    image: str = Field(
        description=(
            "The container Image every Function runs, as an ECR reference with a "
            "tag other than ``latest``. May use ``${...}`` placeholders such as "
            "``${lambwright.version}`` and ``${terraform.NAME}``."
        )
    )
    #: Optional Terraform statefile for ``${terraform.NAME}`` values.
    terraform: TerraformConfig | None = Field(
        default=None,
        description=(
            "The Terraform statefile whose outputs ``${terraform.NAME}`` "
            "placeholders may use. Optional."
        ),
    )
    #: The Environments, keyed by name.
    environments: dict[str, EnvironmentSpec] = Field(
        description=(
            "The Environments the project is released to, keyed by Environment "
            "name (the Terraform workspace of the same name)."
        )
    )
    #: The Functions, keyed by name.
    functions: dict[str, FunctionConfig] = Field(
        description="The Functions of the project, keyed by Function name."
    )
    #: Project-scope secrets.
    secrets: SecretsBlock = Field(
        default_factory=_no_secrets,
        description="The Secrets shared by every Function. Optional.",
    )

    @model_validator(mode="after")
    def _literals_where_state_is_not_yet_read(self) -> Config:
        """
        Refuse placeholders in values needed before the Terraform state is read.

        Returns:
            The unchanged config.

        """
        LiteralPlaceholderGuard(self).check()
        return self
