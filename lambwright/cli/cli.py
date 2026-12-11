from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from importlib.metadata import Distribution
from pathlib import Path
from typing import TYPE_CHECKING

import boto3
import click
import semver
from rich.table import Table

import lambwright

from ..settings import Settings
from .utils import console, print_error, print_info

if TYPE_CHECKING:
    from datetime import datetime

#: AWS profile used for code-drop bucket lookups in ADS-PROD.
ADS_PROD_AWS_PROFILE = "sso-ads-prod"


@dataclass
class PackageDistribution:
    #: The bucket in which the distribution is stored
    bucket: str
    #: The version number of the distribution
    version: str
    #: The path to the distribution file in the S3 bucket
    file: Path
    #: The date the distribution was created
    last_modified: datetime

    @property
    def s3_path(self) -> str:
        """
        Return the S3 path to the distribution file.

        Returns:
            The S3 path to the distribution file.

        """
        return f"s3://{self.bucket}/{self.file}"


def build_aws_session(
    aws_profile: str,
    *,
    region: str | None = None,
) -> boto3.session.Session:
    """
    Build a boto3 session from CLI-selected AWS settings.

    Args:
        aws_profile: AWS shared-config profile name.

    Keyword Args:
        region: Optional AWS region override.

    Returns:
        Configured boto3 session.

    """
    return boto3.Session(profile_name=aws_profile, region_name=region)


def get_latest_version() -> PackageDistribution:
    """
    Look in the code-drop bucket for any new versions of the code.

    Returns:
        The version number of the latest version of the code, sorted
        by semver algorithm.

    """
    settings = Settings()
    session = build_aws_session(ADS_PROD_AWS_PROFILE)
    client = session.client("s3")
    paginator = client.get_paginator("list_objects_v2")
    response_iterator = paginator.paginate(
        Bucket=settings.code_bucket, Prefix="regis_inspector"
    )
    files: dict[str, PackageDistribution] = {}
    for response in response_iterator:
        for obj in response["Contents"]:
            key = obj["Key"]
            # filenames will look lke regis_inspector/regis_inspector-0.1.0.zip
            # Extract the version number
            version = key.split("-")[1]
            version = version.split(".zip")[0]
            distro = PackageDistribution(
                bucket=settings.code_bucket,
                version=version,
                file=Path(key),
                last_modified=obj["LastModified"],
            )
            files[version] = distro

    versions = list(files.keys())
    versions.sort(key=semver.VersionInfo.parse, reverse=True)
    return files[versions[0]]


@click.group()
@click.option("--verbose", "-v", is_flag=True, help="Enable verbose output")
@click.option("--quiet", "-q", is_flag=True, help="Suppress all output except errors")
@click.option(
    "--config-file", type=click.Path(exists=True), help="Custom configuration file path"
)
@click.option(
    "--output",
    type=click.Choice(["json", "table", "text"]),
    default="table",
    help="Output format",
)
@click.pass_context
def cli(
    ctx: click.Context, verbose: bool, quiet: bool, config_file: str | None, output: str
):
    """
    lambwright command line interface.
    """  # noqa: D403
    # Ensure context object exists
    ctx.ensure_object(dict)

    # Store global options in context
    ctx.obj["verbose"] = verbose
    ctx.obj["quiet"] = quiet
    ctx.obj["output"] = output
    ctx.obj["config_file"] = config_file

    if config_file:
        # This will be picked up by the Settings class's settings_customise_sources method
        os.environ["LAMBWRIGHT_CONFIG_FILE"] = config_file

    # Load settings
    try:
        settings = Settings()
        ctx.obj["settings"] = settings
    except Exception as e:  # noqa: BLE001
        print_error(f"Failed to load configuration: {e}")
        sys.exit(1)

    # Configure console based on quiet mode
    if quiet:
        console.quiet = True


@cli.command(name="version", help="Print some version info.")
def version() -> None:
    """
    Print the some version info of this package,
    """
    table = Table(title="lambwright Version Info")
    table.add_column("Package", justify="left", style="cyan", no_wrap=True)
    table.add_column("Version", justify="left", style="yellow", no_wrap=True)

    table.add_row("lambwright", str(lambwright.__version__))
    table.add_row("click", str(Distribution.from_name("click").version))
    table.add_row("rich", str(Distribution.from_name("rich").version))
    table.add_row("pydantic", str(Distribution.from_name("pydantic").version))

    console.print(table)


@cli.command(
    name="check-updates",
    help="Check if there are any lambwright updates available",
)
def check_updates() -> None:
    """
    Look in the code-drop bucket for any new versions of the code.

    Print whether there is a new version available or not.
    """
    distro = get_latest_version()
    current_version = lambwright.__version__
    if semver.compare(current_version, distro.version) < 0:
        click.secho(
            f"New version available: {distro.version} - {distro.s3_path}",
            fg="green",
        )
    else:
        click.secho(
            f"You are running the latest version: {current_version}", fg="green"
        )


@cli.command(name="update", help="Update to the latest version of regis_inspector")
def update() -> None:
    """
    Look in the code-drop bucket for any new versions of the code.

    Update to the latest version if there is one.

    """
    distro = get_latest_version()
    current_version = lambwright.__version__
    if semver.compare(current_version, distro.version) < 0:
        # First, download the file from S3
        settings = Settings()
        session = build_aws_session(ADS_PROD_AWS_PROFILE)
        client = session.client("s3")
        # figure out what OS we're on and use the --python= flag to uv tool
        # install to use the right python version.  For some reason on x86_64
        # Amazon Linux 2023 only, it's not picking up the right python version
        # and failing to install.
        extra: str = ""
        if sys.platform == "linux":
            extra = "--python=python3.12"
        # Get a tempfile to download the file to
        with tempfile.TemporaryDirectory() as tmpdirname:
            tmpfile = Path(tmpdirname) / distro.file.name
            client.download_file(settings.code_bucket, str(distro.file), str(tmpfile))
            # Now, install the new version
            command = ["uv", "tool", "install"]
            if extra:
                command.append(extra)
            command.append(str(tmpfile))
            subprocess.run(command, check=True)
            click.secho(
                f"Updated to version {distro.version} - {distro.s3_path}",
                fg="green",
            )
    else:
        click.secho(
            f"You are running the latest version: {current_version}", fg="green"
        )


@cli.command("settings")
@click.pass_context
def show_settings(ctx: click.Context):
    """
    Settings-related commands.

    """
    output_format = ctx.obj.get("output", "table")
    verbose = ctx.obj.get("verbose", False)
    settings = ctx.obj.get("settings")

    if output_format == "json":
        click.echo(json.dumps(settings.model_dump()))
    elif output_format == "table":
        table = Table(title="Settings", show_header=True, header_style="bold magenta")
        table.add_column("Setting Name", style="cyan")
        table.add_column("Value", style="green")

        for setting_name, setting_value in settings.model_dump().items():
            table.add_row(setting_name, str(setting_value))

        console.print(table)
    else:  # text format
        for setting_name, setting_value in settings.model_dump().items():
            click.echo(f"{setting_name}: {setting_value}")
            click.echo()

    if verbose:
        print_info(f"Found {len(settings.model_dump())} settings")
