"""Say where each Function's ``live`` Alias points, without changing anything."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from lambwright.exc import ReleaseError
from lambwright.services.release_service import LIVE

if TYPE_CHECKING:
    from collections.abc import Sequence

    from lambwright.models.config import FunctionSpec
    from lambwright.services.gateway import LambdaGateway


@dataclass(frozen=True)
class FunctionStatus:
    """
    The live state of one Function.

    Args:
        function: The Lambda function name.
        live_version: The Version the ``live`` Alias points at.
        routing: The Alias's additional Version weights; empty when none.
        image_uri: The Image URI of ``$LATEST``, or ``None`` when unreadable.
        versions: Published Version numbers, ascending numerically.

    """

    #: The Lambda function name.
    function: str
    #: The Version the ``live`` Alias points at.
    live_version: str
    #: The Alias's additional Version weights; empty when none.
    routing: dict[str, float] = field(default_factory=dict)
    #: The Image URI of ``$LATEST``, or ``None`` when unreadable.
    image_uri: str | None = None
    #: Published Version numbers, ascending numerically.
    versions: list[str] = field(default_factory=list)


class StatusService:
    """
    Reads the live state of each Function; never writes.

    Args:
        gateway: The Lambda calls.

    """

    def __init__(self, gateway: LambdaGateway) -> None:
        """Hold the gateway."""
        self._gateway = gateway

    def status(self, specs: Sequence[FunctionSpec]) -> list[FunctionStatus]:
        """
        Read the live Alias and Versions of each Function.

        Args:
            specs: The Functions for the Environment.

        Returns:
            One status per Function, in order.

        Raises:
            ReleaseError: If a Function's ``live`` Alias is missing.

        """
        return [self._one(spec.function_name) for spec in specs]

    def _one(self, name: str) -> FunctionStatus:
        """Read one Function's status."""
        try:
            alias = self._gateway.get_alias(name, LIVE)
        except LookupError as exc:
            raise ReleaseError(str(exc)) from exc
        try:
            image = self._gateway.get_live_configuration(name).image_uri
        except LookupError:
            image = None
        versions = sorted(self._gateway.list_versions(name), key=int)
        return FunctionStatus(name, alias.version, dict(alias.routing), image, versions)
