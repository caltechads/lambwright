"""``schema`` and ``validate``."""

from __future__ import annotations

import json
from pathlib import Path

import click

from lambwright.models.config import Config
from lambwright.services.config_loader import load_config
from lambwright.services.env_files import FunctionEnvValues
from lambwright.services.gateway import BotocraftGateway, BotocraftStateGateway
from lambwright.services.lookups import TerraformLookups
from lambwright.services.validate_service import ValidateService

from .cli import cli
from .options import EXIT_CONFIG, _project_version, _Redactor, _run


@cli.command(help="Print the JSON Schema for lambwright.yml.")
def schema() -> None:
    """Print ``Config.model_json_schema()`` as JSON to stdout."""
    click.echo(json.dumps(Config.model_json_schema(), indent=2))


@cli.command(help="Check lambwright.yml for an Environment; change nothing.")
@click.argument("environment")
@click.option("--config", "config_file", default="lambwright.yml", show_default=True)
@click.option("--terraform", is_flag=True, help="Read the statefile and check Lookups.")
@click.option("--shells", is_flag=True, help="Check Shells and live Aliases in AWS.")
def validate(environment, config_file, terraform, shells):
    """
    Print problems; exit 2 if any is an error.

    Args:
        environment: The Environment name.
        config_file: Path to the configuration file.
        terraform: Read the statefile and check Lookups.
        shells: Check Shells and live Aliases in AWS.

    """
    redactor = _Redactor()

    def go() -> int:
        path = Path(config_file)
        config = load_config(path)
        base_dir = path.resolve().parent
        version = _project_version(base_dir)
        env_values = FunctionEnvValues(config, environment, version, base_dir)
        lookups = (
            TerraformLookups(config.terraform, BotocraftStateGateway())
            if config.terraform
            else None
        )
        env = config.environments.get(environment)
        gateway = BotocraftGateway(env.profile, env.region) if env and shells else None
        service = ValidateService(lookups, gateway)

        def mask(text: str) -> str:
            return env_values.redact(service.redact(text))

        redactor.mask = mask
        problems = service.check(
            config, environment, version, env_values, terraform=terraform, shells=shells
        )
        for problem in problems:
            colour = "red" if problem.level == "error" else "yellow"
            click.echo(
                click.style(problem.level, fg=colour) + f": {mask(problem.message)}"
            )
        failed = any(p.level == "error" for p in problems)
        if not problems:
            click.echo("ok")
        return EXIT_CONFIG if failed else 0

    code = _run(go, redactor)
    if code:
        raise SystemExit(code)
