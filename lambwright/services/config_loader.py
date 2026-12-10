"""Load ``lambwright.yml`` and resolve it for one Environment."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import yaml

from lambwright.exc import ConfigurationError
from lambwright.models.config import Config, FunctionSpec
from lambwright.services.function_names import (
    require_function_name,
    require_project_name,
)
from lambwright.services.replacements import ReplacementValues

if TYPE_CHECKING:
    from pathlib import Path

    from lambwright.services.env_files import EnvSource
    from lambwright.services.lookups import LookupReader, Lookups

#: ``${name}`` or ``${env.NAME}``.
_PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_.]*)\}")


class _LazyState:
    """
    Reads the statefile on the first ``${terraform.X}`` and no sooner.

    Args:
        config: The loaded file.
        lookups: Reads the statefile, if any.
        replacements: Replacements for the statefile URL.

    """

    def __init__(
        self,
        config: Config,
        lookups: Lookups | None,
        replacements: dict[str, str],
    ) -> None:
        """Hold the collaborators; read nothing."""
        self._declared = config.terraform is not None
        self._lookups = lookups
        self._replacements = replacements
        self._values: LookupReader | None = None

    def get(self, name: str) -> str:
        """
        Return one Lookup, reading the state if this is the first.

        Args:
            name: The ``NAME`` of ``${terraform.NAME}``.

        Returns:
            The Lookup as text.

        Raises:
            ConfigurationError: If there is no ``terraform:`` block or the
                Lookup cannot be resolved.

        """
        return self._reader().get(name)

    def get_typed(self, name: str) -> object:
        """
        Return the decoded JSON value of one Lookup, reading the state if first.

        Args:
            name: The ``NAME`` of ``${terraform.NAME}``.

        Returns:
            The value: a string, number, bool, list, map or ``None``.

        Raises:
            ConfigurationError: If there is no ``terraform:`` block or the
                Lookup cannot be resolved.

        """
        return self._reader().get_typed(name)

    def _reader(self) -> LookupReader:
        """
        Load the state on first use.

        Returns:
            The Lookups of the state.

        Raises:
            ConfigurationError: If there is no ``terraform:`` block.

        """
        if not self._declared or self._lookups is None:
            msg = "no terraform block declared"
            raise ConfigurationError(msg)
        if self._values is None:
            self._values = self._lookups.load(self._replacements)
        return self._values

    def redact(self, text: str) -> str:
        """
        Mask sensitive values in ``text``.

        Args:
            text: Any text that may contain Lookup values.

        Returns:
            The text with sensitive values masked.

        """
        return self._values.redact(text) if self._values else text


def _replace(
    text: str,
    values: dict[str, str],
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

    return _PLACEHOLDER.sub(fill, text)


def _walk(node: Any, values: dict[str, str], state: LookupReader | None = None) -> Any:
    """
    Fill placeholders in every string under ``node``.

    Args:
        node: Parsed YAML.
        values: Replacements keyed by placeholder name.
        state: Source of ``${terraform.X}`` values.

    Returns:
        The same structure with placeholders filled.

    """
    if isinstance(node, str):
        return _replace(node, values, state)
    if isinstance(node, dict):
        return {k: _walk(v, values, state) for k, v in node.items()}
    if isinstance(node, list):
        return [_walk(v, values, state) for v in node]
    return node


def _mentions_terraform(node: object) -> bool:
    """
    Tell whether any string under ``node`` holds ``${terraform.``.

    Args:
        node: A dumped model: strings, lists and mappings.

    Returns:
        ``True`` if a string anywhere under it mentions the namespace.

    """
    if isinstance(node, str):
        return "${terraform." in node
    if isinstance(node, dict):
        return any(_mentions_terraform(v) for v in node.values())
    if isinstance(node, (list, tuple)):
        return any(_mentions_terraform(v) for v in node)
    return False


def uses_terraform(config: Config, environment: str) -> bool:
    """
    Tell whether resolving ``environment`` would read ``${terraform.X}``.

    Looks at the Image, each Function's settings with the override for
    ``environment`` (no other Environment's), and every Secret's KMS keys.

    Args:
        config: The loaded file.
        environment: Environment name.

    Returns:
        ``True`` if any of those holds a ``${terraform.`` placeholder.

    """
    blocks = [config.secrets, *(fn.secrets for fn in config.functions.values())]
    nodes: list[object] = [config.image]
    for block in blocks:
        nodes.append(block.default_kms_key_arn)
        nodes.extend(entry.kms_key_arn for entry in block.entries.values())
    for fn in config.functions.values():
        nodes.append(
            fn.model_dump(exclude={"per_environment_overrides", "secrets", "env_files"})
        )
        override = fn.per_environment_overrides.get(environment)
        if override:
            nodes.append(override.model_dump(exclude_none=True))
    return any(_mentions_terraform(n) for n in nodes)


def function_name(project: str, environment: str, name: str) -> str:
    """
    Build the Lambda function name of a Function in an Environment.

    Args:
        project: The project name.
        environment: The Environment name.
        name: The Function name in the file.

    Returns:
        ``<project>-<name>-<environment>``.

    """
    return f"{project}-{name}-{environment}"


def load_config(path: Path) -> Config:
    """
    Parse the file without filling placeholders.

    Args:
        path: Path to ``lambwright.yml``.

    Returns:
        The validated structure.

    Raises:
        ConfigurationError: If the file is missing or invalid.

    """
    try:
        raw = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as exc:
        msg = f"cannot read {path}: {exc}"
        raise ConfigurationError(msg) from exc
    try:
        return Config.model_validate(raw)
    except ValueError as exc:
        msg = f"{path} is invalid: {exc}"
        raise ConfigurationError(msg) from exc


def _env_placeholders(env: EnvSource | None, name: str | None) -> dict[str, str]:
    """
    Key one Function's Env values as ``env.X`` placeholders.

    Args:
        env: The Env values, or ``None`` for none.
        name: The Function; ``None`` for the Environment's files alone.

    Returns:
        ``env.<KEY>`` to value.

    """
    source = env.for_function(name).values if env is not None else {}
    return {f"env.{k}": v for k, v in source.items()}


def resolve(  # noqa: PLR0913  (config, Environment, version and value sources)
    config: Config,
    environment: str,
    version: str,
    env: EnvSource | None = None,
    lookups: Lookups | None = None,
    *,
    only: list[str] | None = None,
) -> list[FunctionSpec]:
    """
    Build the ``FunctionSpec`` of each Function for one Environment.

    Args:
        config: The loaded file.
        environment: Environment name, a key of ``config.environments``.
        version: The project version; becomes the Image tag.
        env: Values for ``${env.X}``, from the Env files: each Function's own
            layered values, and the Environment's alone for the Image.  A
            Function's files are read only when its settings (with the
            override for ``environment``) use ``${env.X}``, the Image's only
            when the Image does; a Secret's ``${env.X}`` reads nothing here.
        lookups: Reads the statefile for ``${terraform.X}``; read only when a
            placeholder uses it.

    Keyword Args:
        only: Restrict to these Function names.

    Returns:
        One spec per Function, in file order.

    Raises:
        ConfigurationError: If the Environment or a Function is unknown, the
            composed function name is not one AWS Lambda accepts (checked first,
            before any Env file or statefile is read), a placeholder has no
            value, the Image has no tag, a ``secrets:`` section is unusable, or
            an Env file that is needed cannot be read.

    """
    if environment not in config.environments:
        msg = f"unknown environment {environment!r}; have {sorted(config.environments)}"
        raise ConfigurationError(msg)
    unknown = set(only or []) - set(config.functions)
    if unknown:
        msg = f"unknown function(s): {sorted(unknown)}"
        raise ConfigurationError(msg)
    require_project_name(config.project)
    for name in config.functions:
        if not only or name in only:
            require_function_name(config.project, name, environment)
    replacements = ReplacementValues(config.project, environment, version)
    state = _LazyState(config, lookups, replacements.values())
    image_env = _env_placeholders(env, None) if "${env." in config.image else {}
    image = _replace(config.image, {**replacements.values(), **image_env}, state)
    tail = image.rsplit("/", 1)[-1]
    if ":" not in tail or tail.endswith((":", ":latest")):
        msg = f"image {state.redact(image)!r} must have a tag that is not latest"
        raise ConfigurationError(msg)
    from lambwright.services.secret_declarations import (  # noqa: PLC0415
        SecretDeclarations,
    )

    declarations = SecretDeclarations(config, environment, version, state)
    specs = []
    for name, fn in config.functions.items():
        if only and name not in only:
            continue
        merged = fn.model_dump(
            exclude={"per_environment_overrides", "secrets", "env_files"}
        )
        override = fn.per_environment_overrides.get(environment)
        if override:
            merged.update(override.model_dump(exclude_none=True))
        # Read the Env files only when the settings use them: a Secret's
        # ``${env.X}`` is a value for ``secrets create``, never for this.
        env_values = _env_placeholders(env, name) if "${env." in str(merged) else {}
        merged = _walk(merged, {**replacements.values(name), **env_values}, state)
        secrets = declarations.for_function(name)
        injected = {s.name: f"ssm:{s.path}" for s in secrets}
        specs.append(
            FunctionSpec(
                name=name,
                function_name=function_name(config.project, environment, name),
                image=image,
                command=[merged["handler"]],
                description=merged["description"] or name,
                memory=merged["memory"],
                timeout=merged["timeout"],
                ephemeral_storage=merged["ephemeral_storage"],
                environment={**merged["environment"], **injected},
                secrets=secrets,
            )
        )
    return specs
