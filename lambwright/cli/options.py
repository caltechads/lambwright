"""Options, exit codes and helpers shared by the command modules."""

from __future__ import annotations

import traceback
from dataclasses import dataclass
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
from lambwright.services.env_files import FunctionEnvValues
from lambwright.services.lookups import TerraformLookups
from lambwright.services.validate_service import (
    RecordingLookups,
    validation_locations,
)

from .utils import print_error, stderr_console

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from lambwright.models.config import Config, EnvironmentSpec, FunctionSpec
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


class _Redactor:
    """Masks sensitive Lookup values and Env file values; set once both exist."""

    def __init__(self) -> None:
        """Start as the identity."""
        #: Masks sensitive text; the identity until the file is loaded.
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


@dataclass(frozen=True)
class _Resolved:
    """What a command needs once the file is resolved for one Environment."""

    #: The selected Functions.
    specs: list[FunctionSpec]
    #: Where the Environment lives.
    environment: EnvironmentSpec
    #: The loaded file.
    config: Config
    #: Each Function's Env file values; every value read is masked.
    env: FunctionEnvValues
    #: Masks sensitive Lookup values, then every Env file value read.
    mask: Callable[[str], str]


def _build_specs(
    environment: str,
    config_file: str,
    only: Sequence[str],
    state_gateway: StateGateway,
    redactor: _Redactor,
) -> _Resolved:
    """
    Resolve the Functions for an Environment, masking sensitive values.

    Each Function's ``${env.X}`` come from the Environment's ``env_files``
    followed by its own.  The mask is installed in ``redactor`` before anything
    is read, and covers every Env file value read in this run.

    Args:
        environment: The Environment name.
        config_file: Path to the configuration file.
        only: Function names to limit to; empty for all.
        state_gateway: Reads the Terraform statefile.
        redactor: Receives the combined mask.

    Returns:
        The specs, the Environment, the file, its Env values, and the mask.

    Raises:
        ConfigurationError: If resolution fails; the message is masked.

    """
    path = Path(config_file)
    config = load_config(path)
    recording = (
        RecordingLookups(TerraformLookups(config.terraform, state_gateway))
        if config.terraform
        else None
    )
    base_dir = path.resolve().parent
    version = _project_version(base_dir)
    env = FunctionEnvValues(config, environment, version, base_dir)

    def mask(text: str) -> str:
        return env.redact(recording.redact(text) if recording else text)

    redactor.mask = mask
    try:
        specs = resolve(
            config, environment, version, env, recording, only=list(only) or None
        )
    except ValidationError as exc:
        msg = f"invalid function: {validation_locations(exc)}"
        raise ConfigurationError(msg) from None
    except ConfigurationError as exc:
        raise ConfigurationError(mask(str(exc))) from None
    return _Resolved(specs, config.environments[environment], config, env, mask)


#: The argument and options of ``release``, ``promote``, ``demote``, ``plan``,
#: ``status`` and the ``secrets`` commands.
_common = [
    click.argument("environment"),
    click.option(
        "--config", "config_file", default="lambwright.yml", show_default=True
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
