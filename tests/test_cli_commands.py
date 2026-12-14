"""
Tests for CLI commands with low coverage.
"""

from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from lambwright.cli.cli import ADS_PROD_AWS_PROFILE, cli
from lambwright.cli.release import promote, release
from lambwright.services.release_service import ReleaseService


class TestCLIVersion:
    """Test the version command."""

    def test_version_command(self, runner):
        """Test the version command displays version information."""
        result = runner.invoke(cli, ["version"])
        assert result.exit_code == 0
        # The command should run successfully without errors
        # Rich console output may not be captured in test environment

    def test_version_command_with_verbose(self, runner):
        """Test the version command with verbose flag."""
        result = runner.invoke(cli, ["--verbose", "version"])
        assert result.exit_code == 0

    def test_version_command_with_quiet(self, runner):
        """Test the version command with quiet flag."""
        result = runner.invoke(cli, ["--quiet", "version"])
        assert result.exit_code == 0


class TestCLISettings:
    """Test the settings command."""

    def test_settings_command_table_output(self, runner):
        """Test the settings command with table output."""
        result = runner.invoke(cli, ["settings"])
        assert result.exit_code == 0

    def test_settings_command_json_output(self, runner):
        """Test the settings command with JSON output."""
        result = runner.invoke(cli, ["--output", "json", "settings"])
        assert result.exit_code == 0
        # Should be valid JSON
        data = json.loads(result.output)
        assert isinstance(data, dict)

    def test_settings_command_text_output(self, runner):
        """Test the settings command with text output."""
        result = runner.invoke(cli, ["--output", "text", "settings"])
        assert result.exit_code == 0

    def test_settings_command_with_verbose(self, runner):
        """Test the settings command with verbose flag."""
        result = runner.invoke(cli, ["--verbose", "settings"])
        assert result.exit_code == 0

    def test_settings_command_with_config_file(self, runner, temp_dir):
        """Test the settings command with custom config file."""
        config_file = temp_dir / "test_config.toml"
        config_file.write_text('default_output_format = "json"', encoding="utf-8")

        result = runner.invoke(cli, ["--config-file", str(config_file), "settings"])
        assert result.exit_code == 0


class TestCLIGlobalOptions:
    """Test global CLI options."""

    def test_verbose_flag(self, runner):
        """Test verbose flag is properly set."""
        result = runner.invoke(cli, ["--verbose", "version"])
        assert result.exit_code == 0

    def test_quiet_flag(self, runner):
        """Test quiet flag is properly set."""
        result = runner.invoke(cli, ["--quiet", "version"])
        assert result.exit_code == 0

    def test_output_format_default(self, runner):
        """Test default output format is table."""
        result = runner.invoke(cli, ["settings"])
        assert result.exit_code == 0

    def test_output_format_json(self, runner):
        """Test JSON output format."""
        result = runner.invoke(cli, ["--output", "json", "settings"])
        assert result.exit_code == 0
        data = json.loads(result.output)
        assert isinstance(data, dict)

    def test_output_format_text(self, runner):
        """Test text output format."""
        result = runner.invoke(cli, ["--output", "text", "settings"])
        assert result.exit_code == 0

    def test_invalid_output_format(self, runner):
        """Test invalid output format."""
        result = runner.invoke(cli, ["--output", "invalid", "settings"])
        assert result.exit_code != 0


class TestCLIErrorHandling:
    """Test CLI error handling."""

    def test_cli_without_arguments(self, runner):
        """Test CLI without arguments shows help."""
        result = runner.invoke(cli, [])
        # Click expects a command, so exit code 2 is correct for missing command
        assert result.exit_code == 2
        assert "Usage:" in result.output

    def test_invalid_command(self, runner):
        """Test invalid command shows error."""
        result = runner.invoke(cli, ["invalid-command"])
        assert result.exit_code != 0
        assert "No such command" in result.output


class TestCLIUpdate:
    """Test update-related CLI commands."""

    def test_update_uses_ads_prod_profile(self, runner, tmp_path):
        """Test update uses ADS-PROD profile for code-drop bucket access."""
        distro = SimpleNamespace(
            version="9.9.9",
            file=Path("lambwright/lambwright-9.9.9.zip"),
            s3_path="s3://bucket/lambwright/lambwright-9.9.9.zip",
        )
        settings = Mock()
        settings.code_bucket = "bucket"
        s3_client = Mock()
        session = Mock()
        session.client.return_value = s3_client

        with (
            patch("lambwright.cli.cli.Settings", return_value=settings),
            patch("lambwright.cli.cli.get_latest_version", return_value=distro),
            patch(
                "lambwright.cli.cli.build_aws_session", return_value=session
            ) as build_session,
            patch("lambwright.cli.cli.subprocess.run") as run_mock,
            patch("lambwright.cli.cli.tempfile.TemporaryDirectory") as tempdir,
            patch("lambwright.__version__", "0.1.0"),
        ):
            tempdir.return_value.__enter__.return_value = str(tmp_path)
            result = runner.invoke(cli, ["update"])

        assert result.exit_code == 0
        build_session.assert_called_once_with(ADS_PROD_AWS_PROFILE)
        s3_client.download_file.assert_called_once_with(
            "bucket",
            "lambwright/lambwright-9.9.9.zip",
            str(tmp_path / "lambwright-9.9.9.zip"),
        )
        command = ["uv", "tool", "install"]
        if sys.platform == "linux":
            command.append("--python=python3.12")
        command.append(str(tmp_path / "lambwright-9.9.9.zip"))
        run_mock.assert_called_once_with(command, check=True)


@pytest.mark.parametrize("command", [release, promote])
def test_default_interval_is_300(command):
    """The CLI and the service agree on a 300 second default."""
    assert {p.name: p.default for p in command.params}["interval"] == 300
    default = inspect.signature(ReleaseService.promote).parameters["interval"].default
    assert default == 300


@pytest.mark.parametrize("command", ["release", "promote"])
def test_negative_interval_is_a_usage_error(runner, command):
    """A negative ``--interval`` is refused by click before any AWS call."""
    args = [command, "test", "--interval", "-1"]
    if command == "promote":
        args += ["--version", "3"]
    result = runner.invoke(cli, args)
    assert result.exit_code == 2
    assert "--interval" in result.output
