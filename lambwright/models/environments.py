"""Models for the ``environments:`` mapping of ``lambwright.yml``."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from lambwright.models.validators import _string_to_list


class EnvironmentSpec(BaseModel):
    """Where one Environment lives."""

    #: Reject keys the model does not declare.
    model_config = ConfigDict(extra="forbid")

    #: AWS profile for this Environment.
    profile: str = Field(
        description=(
            "The AWS profile for this Environment. A literal: no "
            "``${terraform.*}`` placeholder."
        )
    )
    #: AWS region.
    region: str = Field(
        default="us-west-2",
        description=(
            "The AWS region of this Environment. A literal: no "
            "``${terraform.*}`` placeholder."
        ),
    )
    #: Env file layers applied to every Function in this Environment.
    env_files: list[str] = Field(
        default_factory=list,
        description=(
            "Env files applied to every Function in this Environment, later files "
            "overriding earlier ones. A single string is one file. Only "
            "``${lambwright.*}`` placeholders are allowed in a path."
        ),
    )

    #: Accept a single path as a one-item list.
    _env_files_list = field_validator("env_files", mode="before")(_string_to_list)
