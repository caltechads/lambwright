"""``schema`` (and, later, ``validate``)."""

from __future__ import annotations

import json

import click

from lambwright.models.config import Config

from .cli import cli


@cli.command(help="Print the JSON Schema for lambwright.yml.")
def schema() -> None:
    """Print ``Config.model_json_schema()`` as JSON to stdout."""
    click.echo(json.dumps(Config.model_json_schema(), indent=2))
