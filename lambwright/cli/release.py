"""``release``, ``promote`` and ``demote``."""

from __future__ import annotations

from typing import TYPE_CHECKING

import click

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
    from lambwright.models.config import FunctionSpec

from .cli import cli
from .options import _apply, _build_specs, _common, _Redactor, _run
from .utils import console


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
