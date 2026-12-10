"""Models for the ``environments:`` mapping of ``lambwright.yml``."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from lambwright.models.validators import _string_to_list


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
