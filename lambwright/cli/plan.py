"""``plan``."""

from __future__ import annotations

from pathlib import Path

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
from lambwright.services.validate_service import (
    RecordingLookups,
    validation_locations,
)

from .cli import cli
from .release import (
    EXIT_CONFIG,
    _apply,
    _common,
    _parse_env_file,
    _project_version,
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


@cli.command(help="Show what release would change; change nothing.")
@_apply(_common)
def plan(environment, config_file, env_file, only):
    """Print the changes release would make; exit 2 if Preflight finds an error."""

    def go() -> int:
        path = Path(config_file)
        config = load_config(path)
        recording = (
            RecordingLookups(
                TerraformLookups(config.terraform, BotocraftStateGateway())
            )
            if config.terraform
            else None
        )
        redact = recording.redact if recording else str
        try:
            specs = resolve(
                config,
                environment,
                _project_version(path.resolve().parent),
                _parse_env_file(Path(env_file) if env_file else None),
                recording,  # type: ignore[arg-type]
                only=list(only) or None,
            )
        except ValidationError as exc:
            msg = f"invalid function: {validation_locations(exc)}"
            raise ConfigurationError(msg) from None
        except ConfigurationError as exc:
            raise ConfigurationError(redact(str(exc))) from None
        env = config.environments[environment]
        gateway = BotocraftGateway(env.profile, env.region)
        preflight = Preflight(
            [
                ShellExists(gateway),
                ImageTagExists(BotocraftEcrGateway(env.profile, env.region)),
                NoReleaseInProgress(gateway),
            ]
        )
        result = PlanService(gateway, preflight, redact).plan(specs)
        _print(result)
        return EXIT_CONFIG if result.failed else 0

    code = _run(go)
    if code:
        raise SystemExit(code)
