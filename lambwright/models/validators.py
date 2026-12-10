"""Validators shared by more than one model."""

from __future__ import annotations

from typing import Any


def _string_to_list(value: Any) -> Any:
    """
    Accept a single string where a list of strings is expected.

    Args:
        value: The configured value.

    Returns:
        A one-item list for a string, otherwise the value unchanged.

    """
    return [value] if isinstance(value, str) else value
