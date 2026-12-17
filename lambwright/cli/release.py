"""``release``, ``promote`` and ``demote``."""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

import click

from lambwright.exc import PromoteStoppedError, ReleaseError
from lambwright.services.gateway import (
    BotocraftCloudWatchGateway,
    BotocraftEcrGateway,
    BotocraftGateway,
    BotocraftParameterGateway,
    BotocraftStateGateway,
    LazyParameterGateway,
)
from lambwright.services.preflight import (
    ImageTagExists,
    NoReleaseInProgress,
    Preflight,
    ShellExists,
)
from lambwright.services.release_service import ReleaseService
from lambwright.services.secret_pinner import SecretPinner

if TYPE_CHECKING:
    from collections.abc import Iterator

    from lambwright.models.config import FunctionSpec

from .cli import cli
from .options import _apply, _build_specs, _common, _Redactor, _run
from .utils import console


def _context(  # noqa: PLR0913
    environment: str,
    config_file: str,
    only: tuple[str, ...],
    redactor: _Redactor,
    *,
    release: bool = False,
    alarms: bool = False,
) -> tuple[list[FunctionSpec], ReleaseService]:
    """
    Resolve the Functions and build the service that acts on them.

    Args:
        environment: The Environment name.
        config_file: Path to the configuration file.
        only: Function names to limit to; empty for all.
        redactor: Receives the mask once the file is loaded.

    Keyword Args:
        release: Run Preflight and pin Secrets before each Release.  ``promote``
            and ``demote`` move Aliases only, so they need neither.
        alarms: Give the service a CloudWatch gateway, for a gradual Promote to read
            the Alias alarms.  ``demote`` and ``plan`` never need one.

    Returns:
        The specs and the ReleaseService, which masks sensitive text.

    """
    resolved = _build_specs(
        environment, config_file, only, BotocraftStateGateway(), redactor
    )
    env = resolved.environment
    gateway = BotocraftGateway(env.profile, env.region)
    checks = pinner = None
    if release:
        checks = Preflight(
            [
                ShellExists(gateway),
                ImageTagExists(BotocraftEcrGateway(env.profile, env.region)),
                NoReleaseInProgress(gateway),
            ]
        )
        # Parameter Store is reached only when a Function has an ssm: reference.
        pinner = SecretPinner(
            LazyParameterGateway(
                lambda: BotocraftParameterGateway(env.profile, env.region)
            )
        )
    cloudwatch = BotocraftCloudWatchGateway(env.profile, env.region) if alarms else None
    service = ReleaseService(
        gateway,
        console.print,
        preflight=checks,
        redact=redactor.mask,
        pinner=pinner,
        cloudwatch=cloudwatch,
    )
    return resolved.specs, service


def _steps(value: str | None) -> list[int]:
    """
    Parse ``--steps``.

    Args:
        value: Comma-separated percentages, or ``None``.

    Returns:
        The percentages; empty for an instant move.

    """
    return [int(p) for p in value.split(",")] if value else []


#: The ``--interval`` option of ``release`` and ``promote``; the default matches
#: ``ReleaseService.promote``.
_interval_option = click.option(
    "--interval",
    type=click.FloatRange(min=0),
    default=300,
    show_default=True,
    help=(
        "Seconds between Steps; must be at least the longest Period x "
        "EvaluationPeriods of the Alias alarms."
    ),
)


@contextmanager
def _demote_hint(environment: str, spec: FunctionSpec) -> Iterator[None]:
    """
    Add the ``demote`` command to a gradual Promote whose automatic Demote failed.

    Args:
        environment: The Environment name.
        spec: The Function being Promoted.

    Yields:
        Nothing; the body runs the Promote.

    Raises:
        ReleaseError: If the automatic Demote failed, naming the command to run.

    """
    try:
        yield
    except PromoteStoppedError as exc:
        if not exc.demote_failed:
            raise
        command = f"lambwright demote {environment} --function {spec.name}"
        msg = f"{exc}; run: {command} --version {exc.prior}"
        raise ReleaseError(msg) from exc


@cli.command(help="Create a Version of each Function from the Image and promote it.")
@_apply(_common)
@click.option(
    "--no-promote", is_flag=True, help="Create Versions but leave live alone."
)
@click.option("--expect-live", default=None, help="Refuse unless live is this Version.")
@click.option(
    "--steps",
    default=None,
    help=(
        "Gradual Promote, e.g. 10,50,100. A gradual Promote reads the Alias alarms "
        "and Demotes if one fires."
    ),
)
@_interval_option
def release(  # noqa: PLR0913, PLR0917  (one parameter per CLI option)
    environment, config_file, only, no_promote, expect_live, steps, interval
):
    """
    Release each Function in file order; stop at the first failure.

    Args:
        environment: The Environment name.
        config_file: Path to the configuration file.
        only: Function names to limit to; empty for all.
        no_promote: Leave ``live`` alone.
        expect_live: Refuse unless ``live`` is this Version.
        steps: Percentages for a gradual Promote.
        interval: Seconds between Steps.

    """
    redactor = _Redactor()

    def go() -> None:
        specs, service = _context(
            environment, config_file, only, redactor, release=True, alarms=True
        )
        for spec in specs:
            with _demote_hint(environment, spec):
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
@click.option(
    "--steps",
    default=None,
    help=(
        "Gradual, e.g. 10,50,100. A gradual Promote reads the Alias alarms and "
        "Demotes if one fires."
    ),
)
@_interval_option
def promote(environment, config_file, only, target, steps, interval):  # noqa: PLR0913, PLR0917
    """
    Move live for the selected Functions.

    Args:
        environment: The Environment name.
        config_file: Path to the configuration file.
        only: Function names to limit to; empty for all.
        target: The Version to make live.
        steps: Percentages for a gradual move.
        interval: Seconds between Steps.

    """
    redactor = _Redactor()

    def go() -> None:
        specs, service = _context(environment, config_file, only, redactor, alarms=True)
        for spec in specs:
            with _demote_hint(environment, spec):
                service.promote(
                    spec.function_name, target, steps=_steps(steps), interval=interval
                )

    _run(go, redactor)


@cli.command(
    help=(
        "Move live back to the previous or a named earlier Version. "
        "When live is split, return to the Version it already points at."
    )
)
@_apply(_common)
@click.option(
    "--version",
    "target",
    default=None,
    help=(
        "An earlier Version. While live is split, demote returns to the "
        "Version live already points at."
    ),
)
def demote(environment, config_file, only, target):
    """
    Demote the selected Functions.

    Args:
        environment: The Environment name.
        config_file: Path to the configuration file.
        only: Function names to limit to; empty for all.
        target: An earlier Version, or ``None`` for the previous one. While
            ``live`` is split, the target is the Version ``live`` already points at.

    """
    redactor = _Redactor()

    def go() -> None:
        specs, service = _context(environment, config_file, only, redactor)
        for spec in specs:
            service.demote(spec.function_name, target)

    _run(go, redactor)
