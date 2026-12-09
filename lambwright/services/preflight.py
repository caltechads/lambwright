"""Checks run before a Release writes anything to Lambda."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from lambwright.exc import ConfigurationError
from lambwright.services.validate_service import Problem

if TYPE_CHECKING:
    from collections.abc import Sequence

    from lambwright.models.config import FunctionSpec
    from lambwright.services.gateway import EcrGateway, LambdaGateway


class PreflightCheck(Protocol):
    """One thing that must be true before a Release."""

    def check(self, spec: FunctionSpec) -> list[Problem]:
        """Return the problems found for one Function."""


class ShellExists:
    """
    The Function's Shell exists.

    Args:
        gateway: The Lambda calls.

    """

    def __init__(self, gateway: LambdaGateway) -> None:
        """Store the gateway."""
        self._gw = gateway

    def check(self, spec: FunctionSpec) -> list[Problem]:
        """
        Check the Shell.

        Args:
            spec: The Function for the Environment.

        Returns:
            An error if the Shell is missing.

        """
        if self._gw.function_exists(spec.function_name):
            return []
        msg = f"Shell {spec.function_name} does not exist (has Terraform created it?)"
        return [Problem("error", msg)]


class ImageTagExists:
    """
    The Image tag is in ECR (releases use tags, so only the tag is checked).

    Args:
        ecr: The ECR calls.

    """

    def __init__(self, ecr: EcrGateway) -> None:
        """Store the gateway."""
        self._ecr = ecr

    def check(self, spec: FunctionSpec) -> list[Problem]:
        """
        Check the tag.

        Args:
            spec: The Function for the Environment.

        Returns:
            An error if the tag is missing or the reference is malformed.

        """
        try:
            found = self._ecr.tag_exists(spec.image)
        except ConfigurationError as exc:
            return [Problem("error", str(exc))]
        if found:
            return []
        return [Problem("error", f"image {spec.image} does not exist in ECR")]


class NoReleaseInProgress:
    """
    No update of ``$LATEST`` is still running.

    Args:
        gateway: The Lambda calls.

    """

    def __init__(self, gateway: LambdaGateway) -> None:
        """Store the gateway."""
        self._gw = gateway

    def check(self, spec: FunctionSpec) -> list[Problem]:
        """
        Check the last update.

        Args:
            spec: The Function for the Environment.

        Returns:
            An error if Lambda is still applying an update; none if the Shell is
            missing (``ShellExists`` reports that).

        """
        try:
            status = self._gw.update_status(spec.function_name)
        except LookupError:
            return []
        if status != "InProgress":
            return []
        return [Problem("error", f"{spec.function_name}: an update is in progress")]


class Preflight:
    """
    Run every check and gather all problems.

    Args:
        checks: The checks, in report order.

    """

    def __init__(self, checks: Sequence[PreflightCheck]) -> None:
        """Store the checks."""
        self._checks = checks

    def run(self, spec: FunctionSpec) -> list[Problem]:
        """
        Run every check.

        Args:
            spec: The Function for the Environment.

        Returns:
            All problems, from every check.

        """
        return [p for c in self._checks for p in c.check(spec)]
