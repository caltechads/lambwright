"""Models for the ``vpc:`` block: as written, as overridden, and as resolved."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from lambwright.models.placeholders import Templated


def _unique(items: list[str]) -> list[str]:
    """
    Refuse a list that repeats an ID.

    Args:
        items: The IDs.

    Raises:
        ValueError: If an ID appears twice; the message never holds an ID.

    Returns:
        The unchanged ``items``.

    """
    if len(set(items)) != len(items):
        msg = "must not repeat an ID"
        raise ValueError(msg)
    return items


#: Subnet IDs: 1 to 16 distinct non-empty strings, or a placeholder.
SubnetIds = Templated[
    Annotated[
        list[Annotated[str, Field(min_length=1)]],
        Field(min_length=1, max_length=16),
        AfterValidator(_unique),
    ]
]

#: Security group IDs: 1 to 5 distinct non-empty strings, or a placeholder.
SecurityGroupIds = Templated[
    Annotated[
        list[Annotated[str, Field(min_length=1)]],
        Field(min_length=1, max_length=5),
        AfterValidator(_unique),
    ]
]


class VpcSettings(BaseModel):
    """The ``vpc:`` block of a Function as written in the file."""

    #: Pydantic settings.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    #: The subnets the Function attaches to.
    subnets: SubnetIds = Field(
        description=(
            "Subnet IDs the Function attaches to: 1 to 16, none repeated. "
            "Accepts a ``${...}`` placeholder for the whole list."
        )
    )
    #: The security groups the Function gets.
    security_groups: SecurityGroupIds = Field(
        description=(
            "Security group IDs of the Function: 1 to 5, none repeated. "
            "Accepts a ``${...}`` placeholder for the whole list."
        )
    )


class VpcOverride(BaseModel):
    """A per-Environment override of the ``vpc:`` block; every key is optional."""

    #: Pydantic settings.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    #: Replaces the Function's subnets for this Environment.
    subnets: SubnetIds | None = Field(
        default=None,
        description="Subnet IDs for this Environment; replaces the Function's own.",
    )
    #: Replaces the Function's security groups for this Environment.
    security_groups: SecurityGroupIds | None = Field(
        default=None,
        description=(
            "Security group IDs for this Environment; replaces the Function's own."
        ),
    )


class VpcSpec(BaseModel):
    """The ``vpc:`` block of one Function for one Environment, resolved."""

    #: The subnet IDs.
    subnets: list[str] = Field(description="Subnet IDs, fully resolved.")
    #: The security group IDs.
    security_groups: list[str] = Field(
        description="Security group IDs, fully resolved."
    )


@dataclass(frozen=True)
class VpcBindingChange:
    """
    How a Function's VPC binding changes, and whether to send it.

    Args:
        kind: ``binding``, ``rebinding`` or ``unbinding``; empty when the
            binding is unchanged.
        send: Whether the binding goes in the update request.

    """

    #: The word to print, or empty when nothing changes.
    kind: Literal["", "binding", "rebinding", "unbinding"]
    #: Whether the binding is sent.
    send: bool
