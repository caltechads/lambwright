"""``secrets create``, ``update``, ``show``, ``diff`` and ``delete``."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import click

from lambwright.exc import ConfigurationError, ReleaseError
from lambwright.services.env_files import mask_values
from lambwright.services.gateway import (
    BotocraftGateway,
    BotocraftParameterGateway,
    BotocraftStateGateway,
)
from lambwright.services.release_service import LIVE
from lambwright.services.secret_catalog import SecretCatalog
from lambwright.services.secret_service import SecretService

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from lambwright.services.env_files import EnvValues
    from lambwright.services.secret_service import SecretChange

from .cli import cli
from .options import _apply, _build_specs, _common, _Redactor, _Resolved, _run
from .utils import print_step, print_table


@dataclass(frozen=True)
class _Secrets:
    """What every ``secrets`` command works with."""

    #: The selected Functions' Secrets.
    catalog: SecretCatalog
    #: Writes and reads Parameter Store.
    service: SecretService
    #: The resolved file, for the Env values.
    resolved: _Resolved

    def values(self) -> dict[str, EnvValues]:
        """
        Read the Env values that supply each selected Secret.

        Returns:
            Env values keyed by Secret path.

        """
        return self.resolved.env.for_secrets(self.catalog.by_function)

    def functions(self, path: str) -> str:
        """
        Label a Secret with the selected Functions that get it.

        Args:
            path: The Secret's path.

        Returns:
            Comma-separated Function names.

        """
        return ", ".join(self.catalog.functions(path))


def _open(
    environment: str, config_file: str, only: Sequence[str], redactor: _Redactor
) -> _Secrets:
    """
    Resolve the file and build the Secret service for an Environment.

    Args:
        environment: The Environment name.
        config_file: Path to the configuration file.
        only: Function names to limit to; empty for all.
        redactor: Receives the mask once the file is loaded.

    Returns:
        The catalog, the service and the resolved file.

    """
    resolved = _build_specs(
        environment, config_file, only, BotocraftStateGateway(), redactor
    )
    catalog = SecretCatalog(resolved.config, resolved.specs)
    env = resolved.environment
    service = SecretService(
        BotocraftParameterGateway(env.profile, env.region),
        lambda line: print_step(redactor.mask(line)),
    )
    return _Secrets(catalog, service, resolved)


def _command(body: Callable[[_Secrets], list[list[str]]], headers: list[str]):
    """
    Build the body shared by every ``secrets`` command.

    Args:
        body: Acts on the Secrets and returns the table rows.
        headers: The table's column titles.

    Returns:
        A function of the command's arguments that runs ``body`` and prints
        its rows, masked, with ``lambwright`` errors turned into exit codes.

    """

    def run(environment: str, config_file: str, only: Sequence[str]) -> None:
        redactor = _Redactor()

        def go() -> None:
            secrets = _open(environment, config_file, only, redactor)
            if not secrets.catalog.secrets():
                print_step("no secrets for the selected functions")
                return
            rows = body(secrets)
            print_table(headers, [[redactor.mask(c) for c in row] for row in rows])

        _run(go, redactor)

    return run


#: Columns of the tables that report a change.
CHANGE_HEADERS = ["Scope", "Functions", "Name", "Path", "Status"]


def _change_rows(secrets: _Secrets, changes: list[SecretChange]) -> list[list[str]]:
    """
    Turn changes into table rows labelled with their Functions.

    Args:
        secrets: The command's Secrets.
        changes: What the service reported.

    Returns:
        One row per change.

    """
    return [
        [c.scope, secrets.functions(c.path), c.name, c.path, c.status] for c in changes
    ]


def _diff(secrets: _Secrets) -> list[list[str]]:
    """
    Compare with Parameter Store.

    Args:
        secrets: The command's Secrets.

    Returns:
        The table rows.

    """
    changes = secrets.service.diff(secrets.catalog.secrets(), secrets.values())
    return _change_rows(secrets, changes)


def _create(secrets: _Secrets) -> list[list[str]]:
    """
    Write the Secrets that do not exist yet.

    Args:
        secrets: The command's Secrets.

    Returns:
        The table rows.

    """
    changes = secrets.service.create(secrets.catalog.secrets(), secrets.values())
    return _change_rows(secrets, changes)


def _update(secrets: _Secrets) -> list[list[str]]:
    """
    Overwrite the Secrets whose value changed.

    Args:
        secrets: The command's Secrets.

    Returns:
        The table rows.

    """
    changes = secrets.service.update(secrets.catalog.secrets(), secrets.values())
    return _change_rows(secrets, changes)


def _show(secrets: _Secrets) -> list[list[str]]:
    """
    Read each Secret's stored version; never its value.

    Args:
        secrets: The command's Secrets.

    Returns:
        The table rows.

    """
    return [
        [
            s.scope,
            secrets.functions(s.path),
            s.name,
            s.path,
            str(s.version) if s.version is not None else "missing",
        ]
        for s in secrets.service.show(secrets.catalog.secrets())
    ]


def _delete(secrets: _Secrets) -> list[list[str]]:
    """
    Delete the Secrets' Parameters.

    Args:
        secrets: The command's Secrets.

    Returns:
        The table rows.

    """
    selected = secrets.catalog.secrets()
    deleted = set(secrets.service.delete(selected))
    paths = dict.fromkeys(s.path for s in selected)
    return [
        [path, secrets.functions(path), "deleted" if path in deleted else "not found"]
        for path in paths
    ]


@cli.group(help="Write and inspect the Secrets lambwright.yml declares.")
def secrets() -> None:
    """Group the ``secrets`` commands."""


@secrets.command(help="Write Secrets that do not exist yet; refuse if one differs.")
@_apply(_common)
def create(environment, config_file, only):
    """
    Create the Secrets.

    Args:
        environment: The Environment name.
        config_file: Path to the configuration file.
        only: Function names to limit to; empty for all.

    """
    _command(_create, CHANGE_HEADERS)(environment, config_file, only)


@secrets.command(
    help="Overwrite Secrets whose value changed; refuse if one is missing."
)
@_apply(_common)
def update(environment, config_file, only):
    """
    Update the Secrets.

    Args:
        environment: The Environment name.
        config_file: Path to the configuration file.
        only: Function names to limit to; empty for all.

    """
    _command(_update, CHANGE_HEADERS)(environment, config_file, only)


@secrets.command(help="List each Secret's scope, path and stored version; no values.")
@_apply(_common)
def show(environment, config_file, only):
    """
    Show the Secrets.

    Args:
        environment: The Environment name.
        config_file: Path to the configuration file.
        only: Function names to limit to; empty for all.

    """
    headers = ["Scope", "Functions", "Name", "Path", "Version"]
    _command(_show, headers)(environment, config_file, only)


@secrets.command(help="Say which Secrets are new, changed or the same; write nothing.")
@_apply(_common)
def diff(environment, config_file, only):
    """
    Compare the Secrets with Parameter Store.

    Args:
        environment: The Environment name.
        config_file: Path to the configuration file.
        only: Function names to limit to; empty for all.

    """
    _command(_diff, CHANGE_HEADERS)(environment, config_file, only)


@secrets.command(help="Delete the Secrets' Parameters; a missing one is skipped.")
@_apply(_common)
def delete(environment, config_file, only):
    """
    Delete the Secrets.

    Args:
        environment: The Environment name.
        config_file: Path to the configuration file.
        only: Function names to limit to; empty for all.

    """
    _command(_delete, ["Path", "Functions", "Result"])(environment, config_file, only)


def _refuse_env_file(resolved: _Resolved, function: str, output: Path) -> None:
    """
    Refuse an output path whose file or backup is one of the Function's Env files.

    Sync renames an existing ``output`` to ``<output>.bak``, so a listed
    ``<output>.bak`` would be overwritten too.  Only paths are compared; no Env
    file is read.

    Args:
        resolved: The resolved file.
        function: The Function's key in ``functions:``.
        output: Where sync would write.

    Raises:
        ConfigurationError: If ``output`` or ``<output>.bak`` is a listed Env
            file; names the path.

    """
    listed = {
        path.resolve()
        for path in resolved.env.paths(None) + resolved.env.paths(function)
    }
    for target in (output, Path(f"{output}.bak")):
        if target.resolve() in listed:
            msg = f"{target} is a listed Env file; choose another output path"
            raise ConfigurationError(msg)


@secrets.command(
    help="Write the live Version's pinned Secrets to a local 0600 file (NAME=value)."
)
@click.argument("environment")
@click.option("--config", "config_file", default="lambwright.yml", show_default=True)
@click.option("--function", "function", required=True, help="The Function to read.")
@click.option(
    "--output",
    required=True,
    type=click.Path(path_type=Path),
    help="The file to write; an existing one is kept as <output>.bak.",
)
def sync(environment, config_file, function, output):
    """
    Write a Function's live pinned Secrets to a local file.

    The values are Secrets: only the names written and the path are printed.

    Args:
        environment: The Environment name.
        config_file: Path to the configuration file.
        function: The Function's key in ``functions:``.
        output: The file to write.

    """
    redactor = _Redactor()

    def go() -> None:
        resolved = _build_specs(
            environment, config_file, [function], BotocraftStateGateway(), redactor
        )
        env = resolved.environment
        service = SecretService(
            BotocraftParameterGateway(env.profile, env.region),
            lambda line: print_step(redactor.mask(line)),
        )
        base = redactor.mask
        redactor.mask = lambda text: mask_values(base(text), service.read_values)
        _refuse_env_file(resolved, function, output)
        [spec] = resolved.specs
        try:
            live = BotocraftGateway(env.profile, env.region).get_environment(
                spec.function_name, LIVE
            )
        except LookupError as exc:
            raise ReleaseError(str(exc)) from exc
        names = service.sync(live, output)
        print_step(f"wrote {', '.join(names) or 'no variables'} to {output}")

    _run(go, redactor)
