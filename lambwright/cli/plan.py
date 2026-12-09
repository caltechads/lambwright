"""``plan``."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

import click

from lambwright.services.gateway import (
    BotocraftEcrGateway,
    BotocraftGateway,
    BotocraftStateGateway,
)
from lambwright.services.plan_service import PlanResult, PlanService
from lambwright.services.preflight import (
    ImageTagExists,
    NoReleaseInProgress,
    Preflight,
    ShellExists,
)
from lambwright.services.status_service import StatusService

if TYPE_CHECKING:
    from collections.abc import Callable

from .cli import cli
from .options import EXIT_CONFIG, _apply, _build_specs, _common, _Redactor, _run


def _print(result: PlanResult, mask: Callable[[str], str]) -> None:
    """
    Print problems, then changes, or say there are none.

    Args:
        result: What ``PlanService`` found.
        mask: Masks sensitive text in every line.

    """
    for problem in result.problems:
        colour = "red" if problem.level == "error" else "yellow"
        click.echo(click.style(problem.level, fg=colour) + f": {mask(problem.message)}")
    for change in result.changes:
        what = f"{change.kind} " if change.kind else ""
        click.echo(
            mask(
                f"{change.function}: {change.field}: {what}{change.old} -> {change.new}"
            )
        )
    for note in result.notes:
        click.echo(mask(note))
    if not result.changes:
        click.echo(
            "no configuration changes; image not compared"
            if result.notes
            else "no changes"
        )


def _mask_strings(data: Any, mask: Callable[[str], str]) -> Any:
    """
    Mask every string in nested lists and dicts, keys included.

    Args:
        data: Plain data, as from ``dataclasses.asdict``.
        mask: Masks one string.

    Returns:
        A copy with every string masked.

    """
    if isinstance(data, str):
        return mask(data)
    if isinstance(data, dict):
        return {_mask_strings(k, mask): _mask_strings(v, mask) for k, v in data.items()}
    if isinstance(data, list | tuple):
        return [_mask_strings(item, mask) for item in data]
    return data


@cli.command(help="Show what release would change; change nothing.")
@_apply(_common)
def plan(environment, config_file, only):
    """
    Print the changes release would make; exit 2 if Preflight finds an error.

    Args:
        environment: The Environment name.
        config_file: Path to the configuration file.
        only: Function names to limit to; empty for all.

    """
    redactor = _Redactor()

    def go() -> int:
        resolved = _build_specs(
            environment, config_file, only, BotocraftStateGateway(), redactor
        )
        env = resolved.environment
        gateway = BotocraftGateway(env.profile, env.region)
        preflight = Preflight(
            [
                ShellExists(gateway),
                ImageTagExists(BotocraftEcrGateway(env.profile, env.region)),
                NoReleaseInProgress(gateway),
            ]
        )
        result = PlanService(gateway, preflight, redactor.mask).plan(resolved.specs)
        _print(result, redactor.mask)
        return EXIT_CONFIG if result.failed else 0

    code = _run(go, redactor)
    if code:
        raise SystemExit(code)


@cli.command(help="Show where live points for each Function; change nothing.")
@_apply(_common)
@click.pass_context
def status(ctx, environment, config_file, only):
    """
    Print each Function's live Version, routing, image and Versions.

    Args:
        ctx: The click context; ``--output json`` prints JSON.
        environment: The Environment name.
        config_file: Path to the configuration file.
        only: Function names to limit to; empty for all.

    """
    redactor = _Redactor()

    def go() -> None:
        resolved = _build_specs(
            environment, config_file, only, BotocraftStateGateway(), redactor
        )
        env = resolved.environment
        gateway = BotocraftGateway(env.profile, env.region)
        rows = StatusService(gateway).status(resolved.specs)
        if ctx.obj.get("output") == "json":
            # Mask every string before json.dumps escapes it; masking the
            # dumped text again could corrupt numbers and break the JSON.
            masked = _mask_strings([asdict(r) for r in rows], redactor.mask)
            click.echo(json.dumps(masked))
            return
        for row in rows:
            routing = ", ".join(f"{v}={w}" for v, w in row.routing.items()) or "-"
            click.echo(
                redactor.mask(
                    f"{row.function}: live={row.live_version} routing={routing} "
                    f"image={row.image_uri or '-'} "
                    f"versions={','.join(row.versions) or '-'}"
                )
            )

    _run(go, redactor)
