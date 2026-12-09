"""``plan``."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any

import click
from pydantic import ValidationError

from lambwright.exc import ConfigurationError
from lambwright.services.config_loader import load_config, resolve
from lambwright.services.gateway import (
    BotocraftEcrGateway,
    BotocraftGateway,
    BotocraftStateGateway,
)
from lambwright.services.lookups import TerraformLookups
from lambwright.services.plan_service import PlanResult, PlanService
from lambwright.services.preflight import (
    ImageTagExists,
    NoReleaseInProgress,
    Preflight,
    ShellExists,
)
from lambwright.services.status_service import StatusService
from lambwright.services.validate_service import (
    RecordingLookups,
    validation_locations,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from lambwright.models.config import EnvironmentSpec, FunctionSpec
    from lambwright.services.gateway import StateGateway

from .cli import cli
from .release import (
    EXIT_CONFIG,
    _apply,
    _common,
    _parse_env_file,
    _project_version,
    _Redactor,
    _run,
)


def _print(result: PlanResult) -> None:
    """Print problems, then changes, or say there are none."""
    for problem in result.problems:
        colour = "red" if problem.level == "error" else "yellow"
        click.echo(click.style(problem.level, fg=colour) + f": {problem.message}")
    for change in result.changes:
        what = f"{change.kind} " if change.kind else ""
        click.echo(
            f"{change.function}: {change.field}: {what}{change.old} -> {change.new}"
        )
    for note in result.notes:
        click.echo(note)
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


@cli.command(help="Show what release would change; change nothing.")
@_apply(_common)
def plan(environment, config_file, env_file, only):
    """Print the changes release would make; exit 2 if Preflight finds an error."""
    redactor = _Redactor()

    def go() -> int:
        specs, env, redactor.mask = _build_specs(
            environment, config_file, env_file, only, BotocraftStateGateway()
        )
        gateway = BotocraftGateway(env.profile, env.region)
        preflight = Preflight(
            [
                ShellExists(gateway),
                ImageTagExists(BotocraftEcrGateway(env.profile, env.region)),
                NoReleaseInProgress(gateway),
            ]
        )
        result = PlanService(gateway, preflight, redactor.mask).plan(specs)
        _print(result)
        return EXIT_CONFIG if result.failed else 0

    code = _run(go, redactor)
    if code:
        raise SystemExit(code)


@cli.command(help="Show where live points for each Function; change nothing.")
@_apply(_common)
@click.pass_context
def status(ctx, environment, config_file, env_file, only):
    """Print each Function's live Version, routing, image and Versions."""
    redactor = _Redactor()

    def go() -> None:
        specs, env, redactor.mask = _build_specs(
            environment, config_file, env_file, only, BotocraftStateGateway()
        )
        rows = StatusService(BotocraftGateway(env.profile, env.region)).status(specs)
        if ctx.obj.get("output") == "json":
            # Mask the raw values before json.dumps escapes them.
            masked = _mask_strings([asdict(r) for r in rows], redactor.mask)
            click.echo(redactor.mask(json.dumps(masked)))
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
