"""Turn pydantic validation errors into one line per field, never showing a value."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping

    from pydantic import ValidationError
    from pydantic_core import ErrorDetails

#: The start of the union tag pydantic gives the ``PlaceholderText`` branch of
#: a ``Templated`` field.
_PLACEHOLDER_TAG = "function-after[_check_placeholder"

#: Reasons that depend only on the error type.
_FIXED: dict[str, str] = {
    "int_parsing": "expected an integer, got text",
    "int_type": "expected an integer",
    "int_from_float": "expected an integer, got a fraction",
    "bool_parsing": "expected true or false, got text",
    "bool_type": "expected true or false",
    "float_parsing": "expected a number, got text",
    "float_type": "expected a number",
    "string_type": "expected text",
    "list_type": "expected a list",
    "dict_type": "expected a map",
    "model_type": "expected a map",
    "missing": "required",
    "extra_forbidden": "not a known setting",
}

#: Reasons that name one of the schema's bounds: error type to the ``ctx`` key
#: holding the bound and the wording.  The bound is the schema's, never input.
_BOUNDS: dict[str, tuple[str, str]] = {
    "greater_than_equal": ("ge", "at least {}"),
    "less_than_equal": ("le", "at most {}"),
    "greater_than": ("gt", "more than {}"),
    "less_than": ("lt", "less than {}"),
    "string_too_short": ("min_length", "at least {} characters"),
    "string_too_long": ("max_length", "at most {} characters"),
    "too_short": ("min_length", "at least {} items"),
    "too_long": ("max_length", "at most {} items"),
}

#: Plural nouns for the element type of a ``list[...]`` or ``dict[...]`` tag.
_ELEMENTS: dict[str, str] = {
    "str": "strings",
    "int": "integers",
    "bool": "booleans",
    "float": "numbers",
}

#: The reason used when the error type is not one this module knows.
_GENERIC = "invalid value"


class _FieldError:
    """
    The one pydantic error chosen to describe a field.

    Args:
        error: The error, taken without its input.
        tag: The union tag that follows the field in ``loc``, if any.

    """

    def __init__(self, error: ErrorDetails, tag: str | None) -> None:
        """
        Hold the error and its union tag.

        Args:
            error: The error, taken without its input.
            tag: The union tag that follows the field in ``loc``, if any.

        """
        #: The error, taken without its input.
        self.error = error
        #: The union tag that follows the field in ``loc``, if any.
        self.tag = tag

    @property
    def from_placeholder_branch(self) -> bool:
        """
        Tell whether the error is the ``PlaceholderText`` branch's.

        Returns:
            ``True`` if the union tag is the placeholder branch's.

        """
        return self.tag is not None and self.tag.startswith(_PLACEHOLDER_TAG)


class ResolveErrorReport:
    """
    Describes a ``pydantic.ValidationError`` as one line per field.

    Each line is ``<field path>: <reason>``, followed by ``, from ${...}``
    when ``provenance`` records the placeholder that filled the field.  The
    union tags of ``Templated`` fields are dropped from the path, and the
    reason comes from the literal branch of the union.  The line is built from
    the error's location, its type and the schema's bounds only: the input
    value, resolved or literal, is never shown.

    Args:
        function: The Function's key in ``functions:``, when the error comes
            from validating one Function's settings; ``None`` when the location
            is already the full path from the file's root.
        provenance: Field path mapped to the first placeholder that filled it.
        override: The filled override settings merged into the Function, so a
            field it supplied is reported under its path; ``None`` for none.
        environment: The Environment the override belongs to, if any.

    """

    def __init__(
        self,
        function: str | None,
        provenance: Mapping[str, str],
        override: Mapping[str, object] | None,
        environment: str | None,
    ) -> None:
        """
        Hold what decides the paths and placeholders; describe nothing.

        Args:
            function: The Function's key, or ``None`` for paths from the root.
            provenance: Field path mapped to the first placeholder that filled it.
            override: The filled override settings, or ``None`` for none.
            environment: The Environment the override belongs to, if any.

        """
        #: The Function's key, or ``None`` for paths from the file's root.
        self._function = function
        #: Field path mapped to the first placeholder that filled it.
        self._provenance = provenance
        #: The filled override settings, or ``None`` for none.
        self._override = override or {}
        #: The Environment the override belongs to, if any.
        self._environment = environment

    def describe(self, exc: ValidationError) -> str:
        """
        Describe a validation failure, one line per field.

        Args:
            exc: The failure.

        Returns:
            The lines, joined by newlines.

        """
        fields = self._by_field(exc)
        return "\n".join(self._line(loc, chosen) for loc, chosen in fields.items())

    def _by_field(self, exc: ValidationError) -> dict[tuple[Any, ...], _FieldError]:
        """
        Choose one error per field, preferring the literal branch of a union.

        Args:
            exc: The failure.

        Returns:
            The field's location (union tags dropped) mapped to its error.

        """
        errors = exc.errors(include_url=False, include_input=False)
        templated = {
            tuple(e["loc"][:i])
            for e in errors
            for i, part in enumerate(e["loc"])
            if str(part).startswith(_PLACEHOLDER_TAG)
        }
        chosen: dict[tuple[Any, ...], _FieldError] = {}
        for error in errors:
            loc, tag = _split(tuple(error["loc"]), templated)
            candidate = _FieldError(error, tag)
            current = chosen.get(loc)
            if current is None or (
                current.from_placeholder_branch
                and not candidate.from_placeholder_branch
            ):
                chosen[loc] = candidate
        return chosen

    def _line(self, loc: tuple[Any, ...], chosen: _FieldError) -> str:
        """
        Render the line for one field.

        Args:
            loc: The field's location, union tags dropped.
            chosen: The error that describes it.

        Returns:
            ``<path>: <reason>``, with ``, from ${...}`` when known.

        """
        path = self._path(loc)
        placeholder = self._provenance.get(path)
        reason = _reason(chosen)
        if chosen.error["type"] == "missing" and placeholder:
            reason = f"required, but {placeholder} is null"
        elif placeholder:
            reason = f"{reason}, from {placeholder}"
        return f"{path}: {reason}" if path else reason

    def _path(self, loc: tuple[Any, ...]) -> str:
        """
        Return the field path for a location.

        Args:
            loc: The location, union tags dropped.

        Returns:
            The dotted path from the file's root.

        """
        dotted = ".".join(str(part) for part in loc)
        if self._function is None:
            return dotted
        prefix = f"functions.{self._function}"
        if self._from_override(loc):
            prefix = f"{prefix}.per_environment_overrides.{self._environment}"
        return f"{prefix}.{dotted}" if dotted else prefix

    def _from_override(self, loc: tuple[Any, ...]) -> bool:
        """
        Tell whether the override supplied the field at a location.

        A ``vpc`` key is judged by itself: the override replaces one key of the
        block and leaves the others to the Function.

        Args:
            loc: The location, union tags dropped.

        Returns:
            ``True`` if the field belongs under the override's path.

        """
        if not loc or loc[0] not in self._override or self._environment is None:
            return False
        if loc[0] == "vpc" and len(loc) > 1:
            vpc = self._override["vpc"]
            return isinstance(vpc, dict) and loc[1] in vpc
        return True


def _split(
    loc: tuple[Any, ...], templated: set[tuple[Any, ...]]
) -> tuple[tuple[Any, ...], str | None]:
    """
    Cut a location at the union tag of the ``Templated`` field it is under.

    Args:
        loc: The error's location.
        templated: Locations of the ``Templated`` fields that failed.

    Returns:
        The field's location and the tag that followed it, or the location
        unchanged and ``None`` when it is not under a ``Templated`` field.

    """
    for size in range(len(loc) - 1, -1, -1):
        if loc[:size] in templated:
            return loc[:size], str(loc[size])
    return loc, None


def _reason(chosen: _FieldError) -> str:
    """
    Word what was wrong, from the error type and the schema's bounds only.

    Args:
        chosen: The error and its union tag.

    Returns:
        The reason, or ``invalid value`` for an error type not known here.

    """
    kind = chosen.error["type"]
    container = _container(chosen.tag)
    if container and (kind.endswith(("_type", "_parsing")) or kind == "int_from_float"):
        return container
    if kind in _FIXED:
        return _FIXED[kind]
    ctx = chosen.error.get("ctx") or {}
    if kind in _BOUNDS:
        return _bound(kind, ctx)
    if kind in {"value_error", "assertion_error"}:
        # A lambwright validator's own message.  Every validator in
        # ``lambwright.models`` words it from field paths, key names and
        # constants only, never the rejected value (pinned by
        # ``test_own_validators_never_echo_the_rejected_value``); a new
        # validator must keep to that.
        return str(ctx.get("error", _GENERIC))
    return _GENERIC


def _bound(kind: str, ctx: Mapping[str, Any]) -> str:
    """
    Word a bound of the schema that a value broke.

    Args:
        kind: The error type, a key of ``_BOUNDS``.
        ctx: The error's context, read only for the bound.

    Returns:
        The reason, as in ``at most 10240``.

    """
    key, wording = _BOUNDS[kind]
    bound = ctx.get(key)
    if kind == "string_too_short" and bound == 1:
        return "must not be empty"
    return wording.format(bound) if isinstance(bound, int | float) else _GENERIC


def _container(tag: str | None) -> str | None:
    """
    Word the expected type of a ``list[...]`` or ``dict[...]`` union branch.

    Args:
        tag: The union tag, as in ``list[str]`` or ``dict[str,nullable[str]]``.

    Returns:
        ``expected a list of strings`` or ``expected a map of strings``, or
        ``None`` when the tag is not a list or map.

    """
    if tag is None or not tag.endswith("]"):
        return None
    head, _, inner = tag[:-1].partition("[")
    if head not in {"list", "dict"}:
        return None
    element = inner.rsplit(",", 1)[-1].removeprefix("nullable[").rstrip("]")
    noun = _ELEMENTS.get(element, "values")
    return f"expected a {'list' if head == 'list' else 'map'} of {noun}"
