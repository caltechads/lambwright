"""The ``Templated[T]`` field type and helpers for ``${...}`` placeholders."""

from __future__ import annotations

import re
from typing import Annotated, TypeVar, Union

from pydantic import AfterValidator, ValidationInfo

#: ``${name}`` or ``${env.NAME}``.
PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_.]*)\}")

#: A whole-value ``${terraform.NAME}`` reference.
_WHOLE_TERRAFORM = re.compile(r"\$\{terraform\.([A-Za-z_][A-Za-z0-9_.]*)\}")

#: The type parameter of :data:`Templated`.
T = TypeVar("T")


def _check_placeholder(value: str, info: ValidationInfo) -> str:
    """
    Accept ``value`` only if it contains a placeholder and is not yet resolved.

    Args:
        value: The candidate string.
        info: Validation info; ``context["resolved"]`` marks post-substitution
            validation.

    Raises:
        ValueError: If ``value`` has no placeholder, or placeholders are no
            longer allowed because the config has been resolved.

    Returns:
        The unchanged ``value``.

    """
    if isinstance(info.context, dict) and info.context.get("resolved"):
        # Never echo ``value``: after substitution it may hold an Env value.
        msg = "expected a literal value, got text that still holds ${...}"
        raise ValueError(msg)
    if not PLACEHOLDER.search(value):
        msg = "not a placeholder string"
        raise ValueError(msg)
    return value


#: A string containing a ``${...}`` placeholder; rejected once resolved.
PlaceholderText = Annotated[str, AfterValidator(_check_placeholder)]

#: A field that is either a literal ``T`` or a placeholder string, used as
#: ``Templated[int]``.  Put constraints inside ``T``, never on the union.
Templated = Union[T, PlaceholderText]


def whole_terraform_ref(text: str) -> str | None:
    """
    Return the ``NAME`` when ``text`` is exactly ``${terraform.NAME}``.

    Args:
        text: The string to inspect.

    Returns:
        The referenced name, or ``None`` if ``text`` is anything else.

    """
    match = _WHOLE_TERRAFORM.fullmatch(text)
    return match.group(1) if match else None
