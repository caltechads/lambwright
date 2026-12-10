"""Fill, merge and validate one Function's settings for one Environment."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from lambwright.exc import ConfigurationError
from lambwright.models.functions import FunctionConfig
from lambwright.models.placeholders import PLACEHOLDER
from lambwright.services.placeholders import replace_text
from lambwright.services.resolve_errors import ResolveErrorReport

if TYPE_CHECKING:
    from collections.abc import Mapping

    from lambwright.models.config import Config
    from lambwright.services.lookups import LookupReader
    from lambwright.services.placeholders import PlaceholderResolver

#: The ``FunctionConfig`` fields that are not settings of the Lambda function.
_NOT_SETTINGS = frozenset({"per_environment_overrides", "secrets", "env_files"})


def merge_settings(
    base: Mapping[str, Any], override: Mapping[str, Any]
) -> dict[str, Any]:
    """
    Merge filled override settings into filled base settings.

    A map is merged key by key, and a key the override sets to ``None``
    removes it; a scalar or a list replaces the base value; a ``None`` setting
    in the override means no override.

    Args:
        base: The Function's filled settings.
        override: The filled override for one Environment.

    Returns:
        A new mapping of the merged settings.

    """
    merged = dict(base)
    for key, value in override.items():
        if value is None:
            continue
        if isinstance(value, dict):
            current = merged.get(key)
            combined = {**(current if isinstance(current, dict) else {}), **value}
            merged[key] = {
                k: v for k, v in combined.items() if not (k in value and v is None)
            }
        else:
            merged[key] = value
    return merged


class ImageFiller:
    """
    Fills the placeholders of the Image reference, which take text only.

    The Image takes ``${env.*}`` from the Environment's Env files, a scalar
    ``${terraform.*}`` and every ``${lambwright.*}`` but ``function``.  Errors
    name the placeholder, never a value.

    Args:
        state: Source of ``${terraform.X}`` values, or ``None`` when there is no
            ``terraform:`` block.

    """

    def __init__(self, state: LookupReader | None) -> None:
        """
        Hold the state; read nothing.

        Args:
            state: Source of ``${terraform.X}`` values, if any.

        """
        #: Source of ``${terraform.X}`` values, if any.
        self._state = state

    def fill(self, image: str, values: Mapping[str, str]) -> str:
        """
        Fill every placeholder of the Image reference.

        Args:
            image: The Image as written in the file.
            values: Replacements keyed by placeholder name.

        Returns:
            The Image with every placeholder filled.

        Raises:
            ConfigurationError: If a placeholder has no value, is
                ``${lambwright.function}``, or is a list, map or null output.

        """
        for match in PLACEHOLDER.finditer(image):
            self._check(match.group(1), values)
        return replace_text(image, values, self._state)

    def _check(self, key: str, values: Mapping[str, str]) -> None:
        """
        Reject a placeholder that cannot give text for the Image.

        Args:
            key: The placeholder name, as in ``terraform.repo``.
            values: Replacements keyed by placeholder name.

        Raises:
            ConfigurationError: If ``key`` is ``lambwright.function`` or a list,
                map or null output.

        """
        if key == "lambwright.function":
            msg = "image: ${lambwright.function} cannot be used; it names one Function"
            raise ConfigurationError(msg)
        if not key.startswith("terraform.") or key in values or self._state is None:
            return
        found = self._state.get_typed(key[len("terraform.") :])
        if found is None or isinstance(found, dict | list):
            kind = "null"
            if isinstance(found, dict):
                kind = "a map"
            elif isinstance(found, list):
                kind = "a list"
            msg = (
                f"image: ${{{key}}} is {kind}; the image takes only a string, "
                "number or bool output"
            )
            raise ConfigurationError(msg)


class FunctionSettingsResolver:
    """
    Resolves the settings of each Function for one Environment.

    The Function's settings and its override for the Environment are filled
    separately (a ``null`` from Terraform drops the setting from the base, so
    the default applies, and means no override in the override), merged with
    :func:`merge_settings`, and validated again through ``FunctionConfig`` with
    the ``resolved`` context, so text that still holds ``${...}`` fails in a
    typed field.  A failure there is reported by :class:`ResolveErrorReport`,
    one line per field naming the placeholder, never an input value.

    Args:
        config: The loaded file.
        environment: The Environment name.
        resolver: Fills placeholders and records which one filled each field.

    """

    def __init__(
        self, config: Config, environment: str, resolver: PlaceholderResolver
    ) -> None:
        """
        Hold the collaborators; fill nothing.

        Args:
            config: The loaded file.
            environment: The Environment name.
            resolver: Fills placeholders and records their provenance.

        """
        #: The loaded file.
        self._config = config
        #: The Environment name.
        self._environment = environment
        #: Fills placeholders and records their provenance.
        self._resolver = resolver

    def uses_env(self, name: str) -> bool:
        """
        Tell whether a Function's settings or its override use ``${env.X}``.

        Args:
            name: The Function's key in ``functions:``.

        Returns:
            ``True`` if any of them mentions ``${env.``.

        """
        base, override = self._written(name)
        return "${env." in str(base) or "${env." in str(override)

    def resolve(self, name: str, values: Mapping[str, str]) -> dict[str, Any]:
        """
        Fill, merge and validate one Function's settings.

        Args:
            name: The Function's key in ``functions:``.
            values: Replacements keyed by placeholder name, for this Function.

        Returns:
            The validated settings as plain values: ``description``,
            ``handler``, ``memory``, ``timeout``, ``ephemeral_storage`` and
            ``environment``.

        Raises:
            ConfigurationError: If the merged settings are invalid; one line
                per field, naming the field and the placeholder that filled
                it, never a value.

        """
        base, override = self._written(name)
        where = f"functions.{name}"
        filled = self._fill(
            override, f"{where}.per_environment_overrides.{self._environment}", values
        )
        merged = merge_settings(self._fill(base, where, values), filled)
        try:
            model = FunctionConfig.model_validate(merged, context={"resolved": True})
        except ValidationError as exc:
            report = ResolveErrorReport(
                name, self._resolver.provenance, filled, self._environment
            )
            raise ConfigurationError(report.describe(exc)) from None
        return model.model_dump(exclude=set(_NOT_SETTINGS))

    def _written(self, name: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """
        Return a Function's settings and its override as written in the file.

        Args:
            name: The Function's key in ``functions:``.

        Returns:
            The base settings (with defaults) and the override's set settings
            (empty if the Environment has none).

        """
        fn = self._config.functions[name]
        base = fn.model_dump(exclude=set(_NOT_SETTINGS))
        override = fn.per_environment_overrides.get(self._environment)
        return base, override.model_dump(exclude_none=True) if override else {}

    def _fill(
        self, settings: Mapping[str, Any], path: str, values: Mapping[str, str]
    ) -> dict[str, Any]:
        """
        Fill each setting, dropping the ones that came out ``None``.

        Args:
            settings: Settings as written.
            path: The field path of ``settings``, for messages and provenance.
            values: Replacements keyed by placeholder name.

        Returns:
            The filled settings without the ``None`` ones.

        """
        filled = {
            key: self._resolver.fill(value, f"{path}.{key}", values)
            for key, value in settings.items()
        }
        written = settings.get("environment")
        if isinstance(written, dict):
            _refuse_null_variables(
                written, filled["environment"], f"{path}.environment"
            )
        return {key: value for key, value in filled.items() if value is not None}


def _refuse_null_variables(
    written: Mapping[str, Any], filled: Mapping[str, Any], path: str
) -> None:
    """
    Reject a variable of a literal ``environment:`` map that a placeholder made null.

    Only a literal ``KEY: ~`` (in an override) removes a variable; a
    ``${terraform.X}`` that is null is an error in the base and in an override.

    Args:
        written: The map as written in the file.
        filled: The same map after filling.
        path: The field path of the map, for the message.

    Raises:
        ConfigurationError: If a written placeholder filled to ``None``; names
            the variable's path and the placeholder, never a value.

    """
    for key, value in written.items():
        if value is not None and filled.get(key) is None:
            msg = (
                f"{path}.{key}: {value} is null; a variable cannot be null "
                "(use KEY: ~ in an override to remove it)"
            )
            raise ConfigurationError(msg)
