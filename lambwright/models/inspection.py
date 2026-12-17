"""Read models for ``lambwright show``."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

    from lambwright.services.live_move import LiveMove


@dataclass(frozen=True)
class VersionFact:
    """
    One published Version and when Lambda registered it.

    Args:
        number: The Version number.
        published: When Lambda published the Version, as an aware UTC time.

    """

    #: The Version number.
    number: str
    #: When Lambda published the Version, as an aware UTC time.
    published: datetime


@dataclass(frozen=True)
class VersionListing:
    """
    Published Versions of one Function, and the ARN of that Function.

    Args:
        versions: Published Versions, without ``$LATEST``. The order is the
            listing order; a snapshot sorts them newest first.
        function_arn: The Function ARN, without a version or alias qualifier.
            Empty when the listing named none.

    """

    #: Published Versions, without ``$LATEST``.
    versions: tuple[VersionFact, ...]
    #: The Function ARN, without a version or alias qualifier.
    function_arn: str


@dataclass(frozen=True)
class VersionView:
    """
    The image and configuration of one Version.

    ``Code.Location`` is not part of this view.

    Args:
        resolved_image_uri: The digest URI Lambda resolved for the image.
        image_uri: The image URI stored on the Version. It may equal
            ``resolved_image_uri``.
        description: The Version description.
        command: The container command.
        memory: Memory in MB.
        timeout: Timeout in seconds.
        ephemeral_storage: Ephemeral storage in MB.
        subnets: Subnet IDs; empty when the Version is not bound to a VPC.
        security_groups: Security group IDs; empty when not bound.
        environment: The Version's environment variables.
        error: Why the Version could not be read, or ``None``.

    """

    #: The digest URI Lambda resolved for the image.
    resolved_image_uri: str = ""
    #: The image URI stored on the Version.
    image_uri: str = ""
    #: The Version description.
    description: str = ""
    #: The container command.
    command: tuple[str, ...] = ()
    #: Memory in MB.
    memory: int = 0
    #: Timeout in seconds.
    timeout: int = 0
    #: Ephemeral storage in MB.
    ephemeral_storage: int = 0
    #: Subnet IDs; empty when the Version is not bound to a VPC.
    subnets: tuple[str, ...] = ()
    #: Security group IDs; empty when not bound.
    security_groups: tuple[str, ...] = ()
    #: The Version's environment variables.
    environment: dict[str, str] = field(default_factory=dict)
    #: Why the Version could not be read, or ``None``.
    error: str | None = None


@dataclass(frozen=True)
class SecretRead:
    """
    One Secret as ``reveal`` read it.

    Args:
        text: The decrypted value, or the error text.
        failed: ``True`` when ``text`` is an error and must be masked.

    """

    #: The decrypted value, or the error text.
    text: str
    #: ``True`` when ``text`` is an error and must be masked.
    failed: bool


@dataclass(frozen=True)
class FunctionSnapshot:
    """
    One Function as ``show`` first reads it.

    Args:
        name: The Function's name as written in the file.
        function_name: The Lambda function name.
        versions: Published Versions, newest number first.
        live_version: The Version the live Alias points at, or ``None``.
        routing: Extra Version weights. Empty when live is not split.
        live_move: The Live move when it names ``live_version``.
        error: Why this Function could not be read fully, or ``None``.

    """

    #: The Function's name as written in the file.
    name: str
    #: The Lambda function name.
    function_name: str
    #: Published Versions, newest number first.
    versions: tuple[VersionFact, ...] = ()
    #: The Version the live Alias points at, or ``None`` when it is missing.
    live_version: str | None = None
    #: Extra Version weights. Empty when live is not split.
    routing: dict[str, float] = field(default_factory=dict)
    #: The Live move when it names the live Version.
    live_move: LiveMove | None = None
    #: Why this Function could not be read fully, or ``None``.
    error: str | None = None
