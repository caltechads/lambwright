"""
Settings management for lambwright.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

from lambwright.exc import ConfigurationError


class Settings(BaseSettings):
    """
    Application settings with cascading configuration support.

    Note:
        The app_name and app_version fields are readonly (frozen=True) and
        cannot be overridden via configuration files or environment variables.
        Other fields remain configurable as normal.

    """

    model_config = SettingsConfigDict(
        extra="ignore",
        env_prefix="LAMBWRIGHT_",
    )

    # Application settings (readonly - cannot be overridden via configuration)
    app_name: str = Field(
        default="lambwright",
        description="Application name",
        frozen=True,
    )
    app_version: str = Field(
        default="0.1.0", description="Application version", frozen=True
    )

    # Write-able settings

    #: S3 bucket holding ``lambwright`` release artifacts for self-update.
    code_bucket: str = Field(
        default="ads-prod-code-drop",
        description="S3 bucket where lambwright release zips are published",
    )

    #: Most polls ``wait_updated`` makes, one second apart, after a VPC change.
    vpc_wait_attempts: int = Field(
        default=900,
        ge=1,
        description=(
            "Most one-second polls Release makes waiting for a Function's VPC "
            "binding to finish updating"
        ),
    )

    # Output settings
    default_output_format: Literal["table", "json", "text"] = Field(
        default="table", description="Default output format"
    )
    enable_colors: bool = Field(default=True, description="Enable colored output")
    quiet_mode: bool = Field(default=False, description="Enable quiet mode")

    # Logging settings
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = Field(
        default="INFO", description="Logging level"
    )
    log_file: str | None = Field(default=None, description="Log file path")

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """
        Load settings from file with cascading configuration.

        Args:
            settings_cls: The settings class being built.
            init_settings: Source of values passed to the constructor.
            env_settings: Source of values from environment variables.
            dotenv_settings: Source of values from a dotenv file.
            file_secret_settings: Source of values from secret files.

        Returns:
            The sources to read, in precedence order.

        """
        # Define configuration file paths in order of precedence
        config_paths = []

        # Global configuration
        if os.name == "nt":  # Windows
            global_config = (
                Path(os.environ.get("PROGRAMDATA", "C:/ProgramData"))
                / "lambwright.toml"
            )
        else:  # Unix-like
            global_config = Path(
                "/etc/lambwright.toml"
            )

        if global_config.exists():
            config_paths.append(global_config)

        # User home configuration
        user_config = (
            Path.home() / ".lambwright.toml"
        )
        if user_config.exists():
            config_paths.append(user_config)

        # Local configuration
        local_config = Path.cwd() / ".lambwright.toml"
        if local_config.exists():
            config_paths.append(local_config)

        config_file = os.environ.get(
            "LAMBWRIGHT_CONFIG_FILE"
        )
        # Explicit configuration file (highest precedence)
        if config_file:
            explicit_config = Path(config_file)
            if explicit_config.exists():
                config_paths.append(explicit_config)

        # Load settings with file configuration
        if config_paths:
            # Use the last (highest precedence) config file
            config_file_path = config_paths[-1]
            return (TomlConfigSettingsSource(settings_cls, config_file_path.resolve()),)

        # Fallback: return the defaults you were passed in, preserving
        # SettingsConfigDict behavior
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            file_secret_settings,
        )

    def get_config_paths(self) -> list[Path]:
        """
        Get list of configuration file paths that were loaded.
        Use this for debugging.

        Returns:
            List of configuration file paths

        """
        paths = []

        # Global configuration
        if os.name == "nt":  # Windows
            global_config = (
                Path(os.environ.get("PROGRAMDATA", "C:/ProgramData"))
                / "lambwright"
                / "config.toml"
            )
        else:  # Unix-like
            global_config = Path(
                "/etc/lambwright/config.toml"
            )

        if global_config.exists():
            paths.append(global_config)

        # User home configuration
        user_config = Path.home() / ".lambwright.toml"
        if user_config.exists():
            paths.append(user_config)

        # Local configuration
        local_config = Path.cwd() / ".lambwright.toml"
        if local_config.exists():
            paths.append(local_config)

        return paths

    def validate_settings(self) -> None:
        """
        Validate settings and ensure required directories exist.

        Raises:
            ConfigurationError: If settings are invalid

        """
        # Validate output format
        if self.default_output_format not in ["table", "json", "text"]:
            msg = f"Invalid output format: {self.default_output_format}"
            raise ConfigurationError(msg)
