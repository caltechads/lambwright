"""``${terraform.NAME}`` values read from a Terraform statefile in S3."""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from lambwright.exc import ConfigurationError

if TYPE_CHECKING:
    from collections.abc import Mapping

    from lambwright.models.config import TerraformConfig
    from lambwright.services.gateway import StateGateway

#: ``${name}`` inside the statefile URL.
_PLACEHOLDER = re.compile(r"\$\{([^}]*)\}")


def statefile_location(
    statefile: str, replacements: Mapping[str, str]
) -> tuple[str, str]:
    """
    Split a statefile URL into bucket and key, filling ``${lambwright.*}``.

    Args:
        statefile: ``s3://<bucket>/<key>``.
        replacements: Replacements keyed by placeholder name.

    Returns:
        ``(bucket, key)``.

    Raises:
        ConfigurationError: If the URL is not S3, has an unknown placeholder, or
            keeps a literal ``{environment}``.

    """

    def fill(match: re.Match[str]) -> str:
        name = match.group(1)
        if not name.startswith("lambwright.") or name not in replacements:
            msg = f"statefile {statefile!r}: unknown placeholder ${{{name}}}"
            raise ConfigurationError(msg)
        return replacements[name]

    url = _PLACEHOLDER.sub(fill, statefile)
    if "{" in url or "}" in url:
        msg = (
            f"statefile {statefile!r}: use ${{lambwright.environment}}, "
            "not {environment}"
        )
        raise ConfigurationError(msg)
    bucket, _, key = url.removeprefix("s3://").partition("/")
    if not url.startswith("s3://") or not bucket or not key:
        msg = f"statefile {statefile!r} must be s3://<bucket>/<key>"
        raise ConfigurationError(msg)
    return bucket, key


class LookupReader(Protocol):
    """What ``resolve`` needs from the Lookups of one state."""

    def get(self, name: str) -> str:
        """
        Return the text of one Lookup.

        Args:
            name: The ``NAME`` of ``${terraform.NAME}``.

        """
        ...

    def redact(self, text: str) -> str:
        """
        Mask sensitive values in ``text``.

        Args:
            text: Any text that may contain Lookup values.

        """
        ...

    def get_typed(self, name: str) -> object:
        """
        Return the decoded JSON value of one Lookup.

        Args:
            name: The ``NAME`` of ``${terraform.NAME}``.

        """
        ...


class Lookups(Protocol):
    """A source of Lookups: real, recording or skipped."""

    def load(self, replacements: Mapping[str, str]) -> LookupReader:
        """
        Read the state once.

        Args:
            replacements: Replacements for the statefile URL.

        """
        ...


@dataclass(frozen=True)
class Output:
    """
    One Terraform output.

    Args:
        value: The decoded JSON value.
        sensitive: Whether Terraform marked it sensitive.

    """

    #: The decoded JSON value; kept out of ``repr`` because it may be sensitive.
    value: object = field(repr=False)
    #: Whether Terraform marked it sensitive.
    sensitive: bool


def _as_text(value: object) -> str | None:
    """
    Render a scalar output as text.

    Args:
        value: A decoded JSON value.

    Returns:
        The text, or ``None`` for a list, map or null.

    """
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str | int | float):
        return str(value)
    return None


#: A number is masked only when its text is at least this long; a shorter one
#: (``7``) would corrupt unrelated JSON.
_MIN_NUMBER_MASK_LENGTH = 4

#: How many output names the not-in-state error lists.
_MAX_AVAILABLE_SHOWN = 5


def _leaf_texts(value: object) -> set[str]:
    """
    Collect the texts to mask from inside a list or map.

    Args:
        value: A decoded JSON value.

    Returns:
        Every string leaf and every number leaf whose text is 4+ characters.
        Map keys, booleans and null are not collected.

    """
    if isinstance(value, bool) or value is None:
        return set()
    if isinstance(value, str):
        return {value}
    if isinstance(value, int | float):
        text = str(value)
        return {text} if len(text) >= _MIN_NUMBER_MASK_LENGTH else set()
    if isinstance(value, dict):
        value = list(value.values())
    found: set[str] = set()
    for child in value if isinstance(value, list) else ():
        found |= _leaf_texts(child)
    return found


def _secret_forms(value: object) -> set[str]:
    """
    Every text of a sensitive output that must be masked, in all escapes.

    Args:
        value: The decoded JSON value of a sensitive output.

    Returns:
        The raw, ``repr()``-escaped and JSON-escaped forms of each text.

    """
    if isinstance(value, dict | list):
        texts = _leaf_texts(value)
    else:
        text = _as_text(value)
        texts = {text} if text else set()
    return {
        form
        for t in texts
        if t
        for form in (
            t,
            repr(t)[1:-1],
            json.dumps(t)[1:-1],
            json.dumps(t, ensure_ascii=False)[1:-1],
        )
    }


@dataclass(frozen=True)
class LookupValues:
    """
    The declared Lookups resolved against one state.

    Args:
        declared: ``NAME`` mapped to the output name.
        outputs: Declared outputs present in the state.
        available: Names, never values, of every output in the state.

    """

    #: ``NAME`` mapped to the output name.
    declared: Mapping[str, str]
    #: Declared outputs present in the state.
    outputs: Mapping[str, Output] = field(repr=False)
    #: Names, never values, of every output in the state.
    available: frozenset[str] = frozenset()

    def get_typed(self, name: str) -> object:
        """
        Return the decoded JSON value of one Lookup.

        Args:
            name: The ``NAME`` of ``${terraform.NAME}``.

        Returns:
            The value: a string, number, bool, list, map or ``None``.

        Raises:
            ConfigurationError: If the name is undeclared or the output is
                absent from the state.

        """
        if name not in self.declared:
            known = ", ".join(sorted(self.declared)) or "none"
            msg = f"unknown lookup {name!r}; declared: {known}"
            raise ConfigurationError(msg)
        output_name = self.declared[name]
        if output_name not in self.outputs:
            msg = (
                f"terraform output {output_name!r} (lookup {name!r}) "
                "is not in the statefile"
            )
            if self.available:
                msg += f"; available: {self._closest(output_name)}"
            raise ConfigurationError(msg)
        return self.outputs[output_name].value

    def _closest(self, output_name: str) -> str:
        """
        Name the state's outputs nearest to a missing one.

        Args:
            output_name: The output that is not in the state.

        Returns:
            Up to five names, closest first; never values.

        """
        close = difflib.get_close_matches(
            output_name, sorted(self.available), n=_MAX_AVAILABLE_SHOWN, cutoff=0
        )
        return ", ".join(close)

    def get(self, name: str) -> str:
        """
        Return the text of one Lookup.

        Args:
            name: The ``NAME`` of ``${terraform.NAME}``.

        Returns:
            The output value as text.

        Raises:
            ConfigurationError: If the name is undeclared, the output is absent,
                or the output is a list, map or null.

        """
        value = self.get_typed(name)
        text = _as_text(value)
        if text is None:
            msg = (
                f"terraform output {self.declared[name]!r} "
                "is not a string, number or bool"
            )
            raise ConfigurationError(msg)
        return text

    def redact(self, text: str) -> str:
        """
        Replace every sensitive output value with ``***``.

        The ``repr()``-escaped and JSON-escaped forms of each value are masked
        too, so a value formatted with ``!r`` or serialized before masking
        does not survive.

        Args:
            text: Any text that may contain Lookup values.

        Returns:
            The text with sensitive values masked.

        """
        secrets = {
            form
            for out in self.outputs.values()
            if out.sensitive
            for form in _secret_forms(out.value)
        }
        for secret in sorted(secrets, key=len, reverse=True):
            text = text.replace(secret, "***")
        return text


class TerraformLookups:
    """
    Reads the statefile and keeps only the declared outputs.

    Args:
        config: The ``terraform:`` block.
        gateway: Reads the statefile from S3.

    """

    def __init__(self, config: TerraformConfig, gateway: StateGateway) -> None:
        """Hold the config and gateway."""
        self._config = config
        self._gateway = gateway

    def load(self, replacements: Mapping[str, str]) -> LookupValues:
        """
        Read the statefile once.

        Args:
            replacements: Replacements for the statefile URL.

        Returns:
            The declared Lookups.

        Raises:
            ConfigurationError: If the URL or the state is unusable.

        """
        bucket, key = statefile_location(self._config.statefile, replacements)
        raw = self._gateway.read(bucket, key, self._config.profile, self._config.region)
        try:
            outputs = json.loads(raw)["outputs"]
            wanted = set(self._config.lookups.values())
            kept = {
                name: Output(o.get("value"), bool(o.get("sensitive", False)))
                for name, o in outputs.items()
                if name in wanted
            }
            available = frozenset(outputs)
        except (ValueError, KeyError, TypeError, AttributeError):
            msg = f"s3://{bucket}/{key} is not a Terraform state with outputs"
            raise ConfigurationError(msg) from None
        return LookupValues(dict(self._config.lookups), kept, available)
