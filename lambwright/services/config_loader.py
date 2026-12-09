"""Load ``lambwright.yml`` and resolve it for one Environment."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import yaml

from lambwright.exc import ConfigurationError
from lambwright.models.config import Config, FunctionSpec
from lambwright.services.replacements import ReplacementValues

if TYPE_CHECKING:
    from pathlib import Path

#: ``${name}`` or ``${env.NAME}``.
_PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_.]*)\}")


def _replace(text: str, values: dict[str, str]) -> str:
    """
    Fill ``${...}`` placeholders in one string.

    Args:
        text: A value from the file.
        values: Replacements keyed by placeholder name.

    Returns:
        The text with every placeholder filled.

    Raises:
        ConfigurationError: If a placeholder has no value, names an unknown
            ``lambwright.*`` value, or uses the ``lookup.`` namespace (use
            ``${terraform.X}``).

    """

    def fill(match: re.Match[str]) -> str:
        key = match.group(1)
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


def _walk(node: Any, values: dict[str, str]) -> Any:
    """
    Fill placeholders in every string under ``node``.

    Args:
        node: Parsed YAML.
        values: Replacements keyed by placeholder name.

    Returns:
        The same structure with placeholders filled.

    """
    if isinstance(node, str):
        return _replace(node, values)
    if isinstance(node, dict):
        return {k: _walk(v, values) for k, v in node.items()}
    if isinstance(node, list):
        return [_walk(v, values) for v in node]
    return node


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


def resolve(
    config: Config,
    environment: str,
    version: str,
    env_file: dict[str, str] | None = None,
    *,
    only: list[str] | None = None,
) -> list[FunctionSpec]:
    """
    Build the ``FunctionSpec`` of each Function for one Environment.

    Args:
        config: The loaded file.
        environment: Environment name, a key of ``config.environments``.
        version: The project version; becomes the Image tag.
        env_file: Values for ``${env.X}``.
        only: Restrict to these Function names.

    Returns:
        One spec per Function, in file order.

    Raises:
        ConfigurationError: If the Environment or a Function is unknown, a
            placeholder has no value, or the Image has no tag.

    """
    if environment not in config.environments:
        msg = f"unknown environment {environment!r}; have {sorted(config.environments)}"
        raise ConfigurationError(msg)
    unknown = set(only or []) - set(config.functions)
    if unknown:
        msg = f"unknown function(s): {sorted(unknown)}"
        raise ConfigurationError(msg)
    replacements = ReplacementValues(config.project, environment, version)
    env_values = {f"env.{k}": v for k, v in (env_file or {}).items()}
    image = _replace(config.image, {**replacements.values(), **env_values})
    tail = image.rsplit("/", 1)[-1]
    if ":" not in tail or tail.endswith((":", ":latest")):
        msg = f"image {image!r} must have a tag that is not latest"
        raise ConfigurationError(msg)
    specs = []
    for name, fn in config.functions.items():
        if only and name not in only:
            continue
        merged = fn.model_dump(exclude={"per_environment_overrides"})
        override = fn.per_environment_overrides.get(environment)
        if override:
            merged.update(override.model_dump(exclude_none=True))
        merged = _walk(merged, {**replacements.values(name), **env_values})
        specs.append(
            FunctionSpec(
                name=name,
                function_name=f"{config.project}-{environment}-{name}",
                image=image,
                command=[
                    merged["handler"] or f"{config.package}.functions.{name}.handler"
                ],
                description=merged["description"] or name,
                memory=merged["memory"],
                timeout=merged["timeout"],
                ephemeral_storage=merged["ephemeral_storage"],
                environment=merged["environment"],
            )
        )
    return specs
