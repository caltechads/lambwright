"""Options, exit codes and helpers shared by the command modules."""

from __future__ import annotations

import traceback
from pathlib import Path
from typing import TYPE_CHECKING

import click
import tomllib
from pydantic import ValidationError

from lambwright.exc import (
    ConfigurationError,
    ConflictError,
    LambwrightError,
    ReleaseTimeout,
)
from lambwright.services.config_loader import load_config, resolve
from lambwright.services.lookups import TerraformLookups
from lambwright.services.validate_service import (
    RecordingLookups,
    validation_locations,
)

from .utils import print_error, stderr_console

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from lambwright.models.config import EnvironmentSpec, FunctionSpec
    from lambwright.services.gateway import StateGateway

#: Exit codes (cookiecutter ADR 0003): 0 ok, 1 failure, 2 bad config, 3 timeout,
#: 4 conflict.
EXIT_FAILURE, EXIT_CONFIG, EXIT_TIMEOUT, EXIT_CONFLICT = 1, 2, 3, 4


def _project_version(directory: Path) -> str:
    """
    Read the project version from ``pyproject.toml``.

    Args:
        directory: The project root.

    Returns:
        The version string.

    Raises:
        ConfigurationError: If it cannot be read.

    """
    try:
        return str(
            tomllib.loads((directory / "pyproject.toml").read_text())["project"][
                "version"
            ]
        )
    except (OSError, KeyError, tomllib.TOMLDecodeError) as exc:
        source = directory / "pyproject.toml"
        msg = f"cannot read the project version from {source}: {exc}"
        raise ConfigurationError(msg) from exc


def _parse_env_file(path: Path | None) -> dict[str, str]:
    """
    Read ``KEY=value`` lines.

    Args:
        path: The Env file, if any.

    Returns:
        Its values.

    """
    values: dict[str, str] = {}
    if path is None:
        return values
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


class _Redactor:
    """Masks sensitive Lookup values; set once the Lookups are loaded."""

    def __init__(self) -> None:
        """Start as the identity."""
        #: Masks sensitive text; the identity until the Lookups are loaded.
        self.mask: Callable[[str], str] = str


def _verbose() -> bool:
    """
    Say whether ``--verbose`` was given to the root command.

    Returns:
        ``True`` if it was.

    """
    ctx = click.get_current_context(silent=True)
    return bool(ctx and ctx.find_root().obj and ctx.find_root().obj.get("verbose"))


def _run(fn, redactor: _Redactor | None = None):
    """
    Turn lambwright errors into exit codes, masking sensitive values.

    Args:
        fn: The command body.
        redactor: Masks error text; the identity if ``None``.

    Returns:
        What ``fn`` returns.

    Raises:
        SystemExit: With the exit code for the error, after printing it masked.

    """
    red = redactor or _Redactor()
    try:
        return fn()
    except ConflictError as exc:
        print_error(red.mask(str(exc)))
        raise SystemExit(EXIT_CONFLICT) from None
    except ReleaseTimeout as exc:
        print_error(red.mask(str(exc)))
        raise SystemExit(EXIT_TIMEOUT) from None
    except ConfigurationError as exc:
        print_error(red.mask(str(exc)))
        raise SystemExit(EXIT_CONFIG) from None
    except LambwrightError as exc:
        print_error(red.mask(str(exc)))
        raise SystemExit(EXIT_FAILURE) from None
    except Exception as exc:  # noqa: BLE001  (waiter and AWS errors: mask, then exit 1)
        print_error(red.mask(f"{type(exc).__name__}: {exc}"))
        if _verbose():
            trace = "".join(traceback.format_exception(exc))
            stderr_console.print(red.mask(trace), markup=False, highlight=False)
        raise SystemExit(EXIT_FAILURE) from None


def _build_specs(
    environment: str,
    config_file: str,
    env_file: str | None,
    only: Sequence[str],
    state_gateway: StateGateway,
) -> tuple[list[FunctionSpec], EnvironmentSpec, Callable[[str], str]]:
    """
    Resolve the Functions for an Environment, redacting sensitive Lookup values.

    Args:
        environment: The Environment name.
        config_file: Path to the configuration file.
        env_file: Optional env file path.
        only: Function names to limit to; empty for all.
        state_gateway: Reads the Terraform statefile.

    Returns:
        The specs, the Environment, and a function masking sensitive text.

    Raises:
        ConfigurationError: If resolution fails; the message is redacted.

    """
    path = Path(config_file)
    config = load_config(path)
    recording = (
        RecordingLookups(TerraformLookups(config.terraform, state_gateway))
        if config.terraform
        else None
    )
    redact = recording.redact if recording else str
    try:
        specs = resolve(
            config,
            environment,
            _project_version(path.resolve().parent),
            lookups=recording,
            only=list(only) or None,
            # transitional: removed in Task 7
            env_file=_parse_env_file(Path(env_file) if env_file else None),
        )
    except ValidationError as exc:
        msg = f"invalid function: {validation_locations(exc)}"
        raise ConfigurationError(msg) from None
    except ConfigurationError as exc:
        raise ConfigurationError(redact(str(exc))) from None
    return specs, config.environments[environment], redact


#: The argument and options of ``release``, ``promote``, ``demote``, ``plan`` and
#: ``status``.
_common = [
    click.argument("environment"),
    click.option(
        "--config", "config_file", default="lambwright.yml", show_default=True
    ),
    click.option(
        "--env-file", type=click.Path(exists=True, dir_okay=False), default=None
    ),
    click.option(
        "--function", "only", multiple=True, help="Limit to this Function (repeatable)."
    ),
]


def _apply(options):
    """
    Build a decorator that applies click options in the order listed.

    Args:
        options: click argument and option decorators.

    Returns:
        The decorator.

    """

    def wrap(command):
        for opt in reversed(options):
            command = opt(command)
        return command

    return wrap
