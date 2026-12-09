"""``release``, ``promote`` and ``demote``."""

from __future__ import annotations

import traceback
from typing import TYPE_CHECKING

import click
import tomllib

from lambwright.exc import (
    ConfigurationError,
    ConflictError,
    LambwrightError,
    ReleaseTimeout,
)
from lambwright.services.gateway import (
    BotocraftEcrGateway,
    BotocraftGateway,
    BotocraftStateGateway,
)
from lambwright.services.preflight import (
    ImageTagExists,
    NoReleaseInProgress,
    Preflight,
    ShellExists,
)
from lambwright.services.release_service import ReleaseService

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from lambwright.models.config import FunctionSpec

from .cli import cli
from .utils import console, print_error, stderr_console

#: Exit codes (cookiecutter ADR 0003): 0 ok, 1 failure, 2 bad config, 3 timeout, 4 conflict.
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
        msg = f"cannot read the project version from {directory / 'pyproject.toml'}: {exc}"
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
    """Say whether ``--verbose`` was given to the root command."""
    ctx = click.get_current_context(silent=True)
    return bool(ctx and ctx.find_root().obj and ctx.find_root().obj.get("verbose"))


def _run(fn, redactor: _Redactor | None = None):
    """Turn lambwright errors into exit codes, masking sensitive Lookup values."""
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


def _context(  # noqa: PLR0913  (one parameter per CLI option)
    environment: str,
    config_file: str,
    env_file: str | None,
    only: tuple[str, ...],
    redactor: _Redactor,
    *,
    preflight: bool = False,
) -> tuple[list[FunctionSpec], ReleaseService]:
    """
    Resolve the Functions and build the service that acts on them.

    Args:
        environment: The Environment name.
        config_file: Path to the configuration file.
        env_file: Optional Env file path.
        only: Function names to limit to; empty for all.
        redactor: Receives the mask once the Lookups are loaded.

    Keyword Args:
        preflight: Whether to run Preflight before each Release.

    Returns:
        The specs and the ReleaseService, which masks sensitive text.

    """
    from .plan import _build_specs  # noqa: PLC0415  (plan imports this module)

    specs, env, redactor.mask = _build_specs(
        environment, config_file, env_file, only, BotocraftStateGateway()
    )
    gateway = BotocraftGateway(env.profile, env.region)
    checks = (
        Preflight(
            [
                ShellExists(gateway),
                ImageTagExists(BotocraftEcrGateway(env.profile, env.region)),
                NoReleaseInProgress(gateway),
            ]
        )
        if preflight
        else None
    )
    service = ReleaseService(
        gateway, console.print, preflight=checks, redact=redactor.mask
    )
    return specs, service


def _steps(value: str | None) -> list[int]:
    return [int(p) for p in value.split(",")] if value else []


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
    def wrap(command):
        for opt in reversed(options):
            command = opt(command)
        return command

    return wrap


@cli.command(help="Create a Version of each Function from the Image and promote it.")
@_apply(_common)
@click.option(
    "--no-promote", is_flag=True, help="Create Versions but leave live alone."
)
@click.option("--expect-live", default=None, help="Refuse unless live is this Version.")
@click.option("--steps", default=None, help="Gradual Promote, e.g. 10,50,100.")
@click.option("--interval", type=float, default=60, show_default=True)
def release(  # noqa: PLR0913, PLR0917  (one parameter per CLI option)
    environment, config_file, env_file, only, no_promote, expect_live, steps, interval
):
    """Release each Function in file order; stop at the first failure."""
    redactor = _Redactor()

    def go() -> None:
        specs, service = _context(
            environment, config_file, env_file, only, redactor, preflight=True
        )
        for spec in specs:
            service.release(
                spec,
                promote=not no_promote,
                expect_live=expect_live,
                steps=_steps(steps),
                interval=interval,
            )

    _run(go, redactor)


@cli.command(help="Move live to a Version of one Function.")
@_apply(_common)
@click.option("--version", "target", required=True, help="The Version to make live.")
@click.option("--steps", default=None, help="Gradual, e.g. 10,50,100.")
@click.option("--interval", type=float, default=60, show_default=True)
def promote(environment, config_file, env_file, only, target, steps, interval):  # noqa: PLR0913, PLR0917
    """Move live for the selected Functions."""
    redactor = _Redactor()

    def go() -> None:
        specs, service = _context(environment, config_file, env_file, only, redactor)
        for spec in specs:
            service.promote(
                spec.function_name, target, steps=_steps(steps), interval=interval
            )

    _run(go, redactor)


@cli.command(help="Move live back to the previous (or a named) Version.")
@_apply(_common)
@click.option("--version", "target", default=None, help="A specific earlier Version.")
def demote(environment, config_file, env_file, only, target):
    """Demote the selected Functions."""
    redactor = _Redactor()

    def go() -> None:
        specs, service = _context(environment, config_file, env_file, only, redactor)
        for spec in specs:
            service.demote(spec.function_name, target)

    _run(go, redactor)
