"""Load ``lambwright.yml`` and resolve it for one Environment."""

from __future__ import annotations

from typing import TYPE_CHECKING

import yaml
from pydantic import ValidationError

from lambwright.exc import ConfigurationError
from lambwright.models.config import Config, FunctionSpec
from lambwright.models.vpc import VpcSpec
from lambwright.services.function_names import (
    require_function_name,
    require_project_name,
)
from lambwright.services.function_settings import (
    FunctionSettingsResolver,
    ImageFiller,
)
from lambwright.services.placeholders import PlaceholderResolver
from lambwright.services.replacements import ReplacementValues
from lambwright.services.resolve_errors import ResolveErrorReport
from lambwright.services.secret_declarations import SecretDeclarations

if TYPE_CHECKING:
    from pathlib import Path

    from lambwright.services.env_files import EnvSource
    from lambwright.services.lookups import LookupReader, Lookups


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
        ConfigurationError: If the file is missing or invalid; an invalid
            file is described one line per field, never with a value.

    """
    try:
        raw = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as exc:
        msg = f"cannot read {path}: {exc}"
        raise ConfigurationError(msg) from exc
    try:
        return Config.model_validate(raw)
    except ValidationError as exc:
        report = ResolveErrorReport(None, {}, None, None).describe(exc)
        msg = f"{path} is invalid: {report}"
        raise ConfigurationError(msg) from None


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


def _check_request(config: Config, environment: str, only: list[str] | None) -> None:
    """
    Check the Environment, the Function names and the composed names.

    Args:
        config: The loaded file.
        environment: Environment name.
        only: Restrict to these Function names, if given.

    Raises:
        ConfigurationError: If the Environment or a Function is unknown, or a
            composed function name is not one AWS Lambda accepts.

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


def _resolve_image(
    config: Config,
    env: EnvSource | None,
    replacements: ReplacementValues,
    state: _LazyState,
) -> str:
    """
    Fill the Image reference and check its tag.

    Args:
        config: The loaded file.
        env: Values for ``${env.X}``; the Environment's alone are read, and
            only when the Image uses them.
        replacements: The built-in replacement values.
        state: Source of ``${terraform.X}`` values.

    Returns:
        The filled Image reference.

    Raises:
        ConfigurationError: If a placeholder cannot be filled for the Image or
            the Image has no tag, or ``latest``.

    """
    image_env = _env_placeholders(env, None) if "${env." in config.image else {}
    image = ImageFiller(state).fill(
        config.image, {**replacements.values(), **image_env}
    )
    tail = image.rsplit("/", 1)[-1]
    if ":" not in tail or tail.endswith((":", ":latest")):
        msg = f"image {state.redact(image)!r} must have a tag that is not latest"
        raise ConfigurationError(msg)
    return image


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

    Per Function: fill its settings and its override, merge them, validate
    them, add its Secrets, check that no Secret overwrites a variable, then
    build the spec.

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
            value, the Image has no tag, a ``secrets:`` section is unusable, a
            Secret is named like a variable, an Env file that is needed
            cannot be read, or a Function's filled settings are invalid.

    """
    _check_request(config, environment, only)
    replacements = ReplacementValues(config.project, environment, version)
    state = _LazyState(config, lookups, replacements.values())
    image = _resolve_image(config, env, replacements, state)
    declarations = SecretDeclarations(config, environment, version, state)
    settings = FunctionSettingsResolver(config, environment, PlaceholderResolver(state))
    specs = []
    for name in config.functions:
        if only and name not in only:
            continue
        # Read the Env files only when the settings use them: a Secret's
        # ``${env.X}`` is a value for ``secrets create``, never for this.
        env_values = _env_placeholders(env, name) if settings.uses_env(name) else {}
        merged = settings.resolve(name, {**replacements.values(name), **env_values})
        secrets = declarations.for_function(name, merged["environment"])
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
                vpc=VpcSpec(**merged["vpc"]) if merged["vpc"] else None,
                environment={**merged["environment"], **injected},
                secrets=secrets,
            )
        )
    return specs
