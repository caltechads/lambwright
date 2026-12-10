"""Fill ``${...}`` placeholders in strings and in parsed YAML."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from lambwright.exc import ConfigurationError
from lambwright.models.placeholders import PLACEHOLDER, whole_terraform_ref
from lambwright.services.replacements import ReplacementValues

if TYPE_CHECKING:
    import re
    from collections.abc import Mapping

    from lambwright.services.lookups import LookupReader

#: The message for a list, map or null that is an element of a list.
_ELEMENT_MESSAGE = (
    "an element of a list must be a single value; use ${terraform.X} as the whole list"
)


def replace_text(
    text: str,
    values: Mapping[str, str],
    state: LookupReader | None = None,
) -> str:
    """
    Fill ``${...}`` placeholders in one string.

    Args:
        text: A value from the file.
        values: Replacements keyed by placeholder name.
        state: Source of ``${terraform.X}`` values.

    Returns:
        The text with every placeholder filled.

    Raises:
        ConfigurationError: If a placeholder has no value, names an unknown
            ``lambwright.*`` value, or uses the ``lookup.`` namespace (use
            ``${terraform.X}``).

    """

    def fill(match: re.Match[str]) -> str:
        key = match.group(1)
        if key.startswith("terraform.") and key not in values:
            if state is None:
                msg = "no terraform block declared"
                raise ConfigurationError(msg)
            return state.get(key[10:])
        if key not in values:
            if key.startswith("lookup."):
                msg = f"${{{key}}} is not a namespace; use ${{terraform.{key[7:]}}}"
                raise ConfigurationError(msg)
            if key.startswith("lambwright."):
                known = sorted(
                    k for k in ReplacementValues("", "", "").values("") if "." in k
                )
                if key == "lambwright.function":
                    msg = "${lambwright.function} is only valid inside a function"
                else:
                    msg = f"unknown ${{{key}}}; known: {', '.join(known)}"
                raise ConfigurationError(msg)
            msg = f"no value for ${{{key}}}"
            raise ConfigurationError(msg)
        return values[key]

    return PLACEHOLDER.sub(fill, text)


def _text(value: object) -> str:
    """
    Render a scalar as text the way Terraform outputs are rendered.

    Args:
        value: A string, number or bool.

    Returns:
        The text.

    """
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


class PlaceholderResolver:
    """
    Fills placeholders in parsed YAML, keeping typed ``${terraform.X}`` values.

    Only a whole-value ``${terraform.X}`` can give a list, map or null; every
    other placeholder gives text.  Mapping keys are never touched and a
    substituted value is never expanded again.  Messages name outputs, keys
    and field paths, never values.

    Args:
        state: Source of ``${terraform.X}`` values, or ``None`` when the file
            has no ``terraform:`` block.

    """

    def __init__(self, state: LookupReader | None) -> None:
        """
        Hold the state; fill nothing.

        Args:
            state: Source of ``${terraform.X}`` values, or ``None``.

        """
        #: Source of ``${terraform.X}`` values, if any.
        self._state = state
        #: Field path mapped to the first placeholder that filled it.
        self.provenance: dict[str, str] = {}

    def fill(self, node: Any, path: str, values: Mapping[str, str]) -> Any:
        """
        Fill every placeholder under ``node``.

        Args:
            node: Parsed YAML.
            path: The field path of ``node``, used in messages and provenance.
            values: Replacements keyed by placeholder name.

        Returns:
            The same structure with placeholders filled.

        """
        if isinstance(node, str):
            return self._fill_str(node, path, values, in_list=False)
        if isinstance(node, dict):
            return {k: self.fill(v, f"{path}.{k}", values) for k, v in node.items()}
        if isinstance(node, list):
            return [
                self._fill_item(v, f"{path}[{i}]", values) for i, v in enumerate(node)
            ]
        return node

    def _fill_item(self, node: Any, path: str, values: Mapping[str, str]) -> Any:
        """
        Fill one element of a list, which must end up a single value.

        Args:
            node: The element.
            path: Its field path.
            values: Replacements keyed by placeholder name.

        Returns:
            The filled element.

        """
        if isinstance(node, str):
            return self._fill_str(node, path, values, in_list=True)
        return self.fill(node, path, values)

    def _fill_str(
        self, text: str, path: str, values: Mapping[str, str], *, in_list: bool
    ) -> Any:
        """
        Fill one string, typed if it is a whole-value ``${terraform.X}``.

        Args:
            text: The string.
            path: Its field path.
            values: Replacements keyed by placeholder name.

        Keyword Args:
            in_list: Whether the string is an element of a list.

        Returns:
            The text, or the typed value of a whole-value reference.

        """
        first = PLACEHOLDER.search(text)
        if first is None:
            return text
        self.provenance.setdefault(path, first.group(0))
        name = whole_terraform_ref(text)
        if name is None or f"terraform.{name}" in values or self._state is None:
            return self._fill_text(text, path, values)
        value = self._state.get_typed(name)
        if isinstance(value, dict | list):
            if in_list:
                raise ConfigurationError(_ELEMENT_MESSAGE)
            return self._stringify(value, name, path, "")
        if value is None:
            if in_list:
                raise ConfigurationError(_ELEMENT_MESSAGE)
            return None
        return _text(value)

    def _fill_text(self, text: str, path: str, values: Mapping[str, str]) -> str:
        """
        Fill a string that can only give text.

        Args:
            text: The string.
            path: Its field path.
            values: Replacements keyed by placeholder name.

        Returns:
            The text with every placeholder filled.

        Raises:
            ConfigurationError: If a ``${terraform.X}`` in it is a list or map.

        """
        if self._state is not None:
            for match in PLACEHOLDER.finditer(text):
                key = match.group(1)
                if key.startswith("terraform.") and key not in values:
                    found = self._state.get_typed(key[10:])
                    if isinstance(found, dict | list):
                        kind = "list" if isinstance(found, list) else "map"
                        msg = (
                            f"${{{key}}} is a {kind}, which cannot be part of "
                            f"longer text, at {path}; use it as the whole value"
                        )
                        raise ConfigurationError(self._state.redact(msg))
        return replace_text(text, values, self._state)

    def _stringify(self, value: object, name: str, path: str, where: str) -> Any:
        """
        Convert the scalar leaves of a list or map to text.

        Args:
            value: A decoded JSON value.
            name: The ``NAME`` of the ``${terraform.NAME}`` it came from.
            path: The field path the output fills, for the message.
            where: The key path inside the output.

        Returns:
            The same shape with every leaf as text.

        Raises:
            ConfigurationError: If a leaf is null.

        """
        if isinstance(value, dict):
            return {
                k: self._stringify(v, name, path, f"{where}.{k}")
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [
                self._stringify(v, name, path, f"{where}[{i}]")
                for i, v in enumerate(value)
            ]
        if value is None:
            msg = (
                f"{path}: ${{terraform.{name}}} has a null value at {where.lstrip('.')}"
            )
            raise ConfigurationError(msg)
        return _text(value)
