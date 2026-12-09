"""``schema`` and ``validate``."""

from __future__ import annotations

import json
from pathlib import Path

import click

from lambwright.models.config import Config
from lambwright.services.config_loader import load_config
from lambwright.services.gateway import BotocraftGateway, BotocraftStateGateway
from lambwright.services.lookups import TerraformLookups
from lambwright.services.validate_service import RecordingLookups, ValidateService

from .cli import cli
from .release import (
    EXIT_CONFIG,
    _parse_env_file,
    _project_version,
    _Redactor,
    _run,
)


@cli.command(help="Print the JSON Schema for lambwright.yml.")
def schema() -> None:
    """Print ``Config.model_json_schema()`` as JSON to stdout."""
    click.echo(json.dumps(Config.model_json_schema(), indent=2))


@cli.command(help="Check lambwright.yml for an Environment; change nothing.")
@click.argument("environment")
@click.option("--config", "config_file", default="lambwright.yml", show_default=True)
@click.option("--env-file", type=click.Path(exists=True, dir_okay=False), default=None)
@click.option("--terraform", is_flag=True, help="Read the statefile and check Lookups.")
@click.option("--shells", is_flag=True, help="Check Shells and live Aliases in AWS.")
def validate(environment, config_file, env_file, terraform, shells):
    """Print problems; exit 2 if any is an error."""

    redactor = _Redactor()

    def go() -> int:
        path = Path(config_file)
        config = load_config(path)
        lookups = (
            RecordingLookups(
                TerraformLookups(config.terraform, BotocraftStateGateway())
            )
            if config.terraform
            else None
        )
        if lookups:
            redactor.mask = lookups.redact
        env = config.environments.get(environment)
        gateway = BotocraftGateway(env.profile, env.region) if env and shells else None
        problems = ValidateService(lookups, gateway).check(  # type: ignore[arg-type]
            config,
            environment,
            _project_version(path.resolve().parent),
            _parse_env_file(Path(env_file) if env_file else None),
            terraform=terraform,
            shells=shells,
        )
        for problem in problems:
            colour = "red" if problem.level == "error" else "yellow"
            click.echo(click.style(problem.level, fg=colour) + f": {problem.message}")
        failed = any(p.level == "error" for p in problems)
        if not problems:
            click.echo("ok")
        return EXIT_CONFIG if failed else 0

    code = _run(go, redactor)
    if code:
        raise SystemExit(code)
