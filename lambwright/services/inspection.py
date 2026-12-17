"""Read each Function's Versions, live Alias and Live move for ``show``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from lambwright.models.inspection import FunctionSnapshot, SecretRead
from lambwright.services.gateway import FUNCTION_ARN_PARTS, FUNCTION_ARN_TYPE
from lambwright.services.live_move import LIVE, parse_live_move
from lambwright.services.secret_pinner import SSM_REFERENCE

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from lambwright.models.config import FunctionSpec
    from lambwright.models.inspection import VersionFact, VersionListing, VersionView
    from lambwright.services.gateway import AliasState, ParameterGateway
    from lambwright.services.live_move import LiveMove


class InspectionGateway(Protocol):
    """The Lambda reads a snapshot and a Version view need."""

    def function_exists(self, function_name: str) -> bool:
        """
        Say whether a Function exists.

        Args:
            function_name: The Lambda function name.

        Returns:
            True when the Function's Shell exists.

        """

    def list_version_facts(self, function_name: str) -> VersionListing:
        """
        List published Versions and the Function ARN.

        Args:
            function_name: The Lambda function name.

        Returns:
            The Versions, without ``$LATEST``, and the Function ARN.

        """

    def get_alias(self, function_name: str, alias: str) -> AliasState:
        """
        Read an Alias.

        Args:
            function_name: The Lambda function name.
            alias: The Alias name.

        Raises:
            LookupError: The Alias does not exist.

        Returns:
            Where the Alias points.

        """

    def list_tags(self, function_arn: str) -> dict[str, str]:
        """
        Read the tags on a Function.

        Args:
            function_arn: The Function ARN, with or without a qualifier.

        Returns:
            The tags. Empty when Lambda denies ``lambda:ListTags``.

        """

    def get_version_view(self, function_name: str, number: str) -> VersionView:
        """
        Read one Version's image and configuration.

        Args:
            function_name: The Lambda function name.
            number: The published Version number.

        Returns:
            The image and configuration. ``Code.Location`` is not read.

        """


class InspectionService:
    """
    Read-only snapshot of each Function for ``show``.

    The Version cache lives until this process exits. ``reveal`` reads Secret
    values from that cache and does not call Lambda again.

    Args:
        gateway: Reads Functions, Versions, Aliases and tags.
        parameters: Reads decrypted Parameters for ``reveal``. Snapshot reads
            leave this unset.

    """

    def __init__(
        self,
        gateway: InspectionGateway,
        parameters: ParameterGateway | None = None,
    ) -> None:
        """
        Keep the gateway and an empty Version cache.

        Args:
            gateway: Reads Functions, Versions, Aliases and tags.
            parameters: Reads decrypted Parameters for ``reveal``. Snapshot
                reads leave this unset.

        """
        #: Reads Functions, Versions, Aliases and tags.
        self._gateway = gateway
        #: Reads decrypted Parameters for ``reveal``. Unset for snapshot reads.
        self._parameters = parameters
        #: Version reads kept until this process exits, keyed by function and number.
        self._views: dict[tuple[str, str], VersionView] = {}

    def snapshot(
        self,
        specs: Sequence[FunctionSpec],
        progress: Callable[[str], None],
    ) -> tuple[FunctionSnapshot, ...]:
        """
        Read each Function's Versions, live Alias and Live move.

        Args:
            specs: The Functions for one Environment, in display order.
            progress: Called with each Lambda function name after its read,
                including a read that failed.

        Side Effects:
            Calls ``progress`` once per Function.

        Returns:
            One snapshot per Function, in ``specs`` order.

        """
        rows: list[FunctionSnapshot] = []
        for spec in specs:
            rows.append(self._one(spec))
            progress(spec.function_name)
        return tuple(rows)

    def version(self, function_name: str, number: str) -> VersionView:
        """
        Read one Version, reusing the cached read for this process.

        Args:
            function_name: The Lambda function name.
            number: The published Version number.

        Side Effects:
            Calls the gateway when this pair has not been read yet.

        Returns:
            The cached view, or the view just read.

        """
        key = (function_name, number)
        cached = self._views.get(key)
        if cached is not None:
            return cached
        view = self._gateway.get_version_view(function_name, number)
        self._views[key] = view
        return view

    def reveal(
        self,
        snapshot: FunctionSnapshot,
        function_name: str,
        version: str,
    ) -> dict[str, SecretRead]:
        """
        Read the decrypted value of each Secret on a cached Version.

        Args:
            snapshot: The Function row ``show`` is drawing.
            function_name: The Lambda function name.
            version: The published Version number.

        Side Effects:
            Calls the parameter gateway once per Secret on the cached Version.

        Raises:
            RuntimeError: No parameter gateway was given.
            LookupError: This Version is not in the cache, so Lambda is not read.

        Returns:
            One entry per Secret. ``failed`` is false for plaintext and true
            for that key's error. Other environment variables are omitted.

        """
        parameters = self._parameter_gateway()
        view = self._cached_version(snapshot, function_name, version)
        revealed: dict[str, SecretRead] = {}
        for key, value in view.environment.items():
            match = SSM_REFERENCE.match(value)
            if match is None:
                continue
            raw = match["ver"]
            pinned = None if raw is None else int(raw)
            revealed[key] = self._reveal_one(parameters, match["path"], pinned)
        return revealed

    def _parameter_gateway(self) -> ParameterGateway:
        """
        Return the parameter gateway ``reveal`` reads.

        Raises:
            RuntimeError: No parameter gateway was given.

        Returns:
            The gateway passed to this service.

        """
        if self._parameters is None:
            msg = "reveal needs a parameter gateway"
            raise RuntimeError(msg)
        return self._parameters

    def _cached_version(
        self,
        snapshot: FunctionSnapshot,
        function_name: str,
        version: str,
    ) -> VersionView:
        """
        Return the Version already read for this process.

        Args:
            snapshot: The Function row ``show`` is drawing.
            function_name: The Lambda function name.
            version: The published Version number.

        Raises:
            LookupError: This Version is not in the cache.

        Returns:
            The cached view. Lambda is not called.

        """
        view = self._views.get((function_name, version))
        if view is None:
            msg = (
                f"{snapshot.name} ({function_name}) version {version} has not been read"
            )
            raise LookupError(msg)
        return view

    def _reveal_one(
        self,
        parameters: ParameterGateway,
        path: str,
        pinned: int | None,
    ) -> SecretRead:
        """
        Read one Secret, turning a failure into that key's error text.

        Args:
            parameters: SSM Parameter Store reads.
            path: The Parameter name.
            pinned: The pinned version, or ``None`` for an unpinned path.

        Returns:
            The decrypted value, or the error for this key. ``failed`` is true
            when the read did not return a value.

        """
        try:
            return parameters.reveal_value(path, pinned)
        except Exception as exc:  # noqa: BLE001
            return SecretRead(_text(exc), failed=True)

    def _one(self, spec: FunctionSpec) -> FunctionSnapshot:
        """
        Read one Function, turning a failed read into an error row.

        Args:
            spec: The Function for the Environment.

        Returns:
            The snapshot, with ``error`` set when the read failed.

        """
        try:
            return self._read(spec)
        except Exception as exc:  # noqa: BLE001
            return FunctionSnapshot(
                name=spec.name,
                function_name=spec.function_name,
                error=_text(exc),
            )

    def _read(self, spec: FunctionSpec) -> FunctionSnapshot:
        """
        Read one Function that may be missing its Shell or its live Alias.

        Args:
            spec: The Function for the Environment.

        Returns:
            The snapshot. A missing Shell has no Versions. A missing Alias
            keeps the Versions.

        """
        if not self._gateway.function_exists(spec.function_name):
            return _absent(spec)
        listing = self._gateway.list_version_facts(spec.function_name)
        live_version, routing, error = self._live(spec.function_name)
        live_move, tag_error = self._move(listing.function_arn, live_version)
        return FunctionSnapshot(
            name=spec.name,
            function_name=spec.function_name,
            versions=_newest(listing.versions),
            live_version=live_version,
            routing=routing,
            live_move=live_move,
            error=error or tag_error,
        )

    def _live(
        self, function_name: str
    ) -> tuple[str | None, dict[str, float], str | None]:
        """
        Read the live Alias.

        Args:
            function_name: The Lambda function name.

        Returns:
            The primary Version, the extra weights, and an error when the
            Alias cannot be read. A missing Alias is an error with no primary.

        """
        try:
            alias = self._gateway.get_alias(function_name, LIVE)
        except LookupError as exc:
            return None, {}, str(exc)
        except Exception as exc:  # noqa: BLE001
            return None, {}, _text(exc)
        routing = {
            str(version): float(weight) for version, weight in alias.routing.items()
        }
        return alias.version, routing, None

    def _move(
        self, function_arn: str, live_version: str | None
    ) -> tuple[LiveMove | None, str | None]:
        """
        Read the Live move from the Function's tags.

        Args:
            function_arn: The Function ARN. Empty skips the read.
            live_version: The Alias primary, or ``None`` when it is missing.

        Returns:
            The Live move when it names ``live_version``, and a tag error
            when the read failed. An empty tag map is an absent move.

        """
        if not function_arn:
            return None, None
        try:
            tags = self._gateway.list_tags(function_arn)
        except Exception as exc:  # noqa: BLE001
            return None, _text(exc)
        return _matching_move(tags, live_version), None


def initial_version(snapshot: FunctionSnapshot) -> str | None:
    """
    Choose the Version ``show`` opens for one Function.

    Args:
        snapshot: One Function's startup snapshot.

    Returns:
        The live Version, or the newest number when live is unset, or ``None``
        when the Function has no Versions.

    """
    if snapshot.live_version is not None:
        return snapshot.live_version
    if snapshot.versions:
        return snapshot.versions[0].number
    return None


def _absent(spec: FunctionSpec) -> FunctionSnapshot:
    """
    Return the row for a Function that has no Shell.

    Args:
        spec: The Function for the Environment.

    Returns:
        A snapshot with no Versions and an error naming the Function.

    """
    return FunctionSnapshot(
        name=spec.name,
        function_name=spec.function_name,
        error=(
            f"function {spec.function_name} does not exist (has Terraform created it?)"
        ),
    )


def _newest(facts: tuple[VersionFact, ...]) -> tuple[VersionFact, ...]:
    """
    Sort published Versions so the highest number comes first.

    Args:
        facts: Published Versions in any order.

    Returns:
        The same Versions, newest number first.

    """
    return tuple(sorted(facts, key=lambda fact: int(fact.number), reverse=True))


def _qualifier(version_arn: str) -> str:
    """
    Return the Version number on a qualified function ARN.

    Args:
        version_arn: A function ARN, with or without a qualifier.

    Returns:
        The qualifier, or ``""`` when ``version_arn`` has none.

    """
    parts = version_arn.split(":")
    if len(parts) <= FUNCTION_ARN_PARTS or parts[FUNCTION_ARN_TYPE] != "function":
        return ""
    return parts[FUNCTION_ARN_PARTS]


def _matching_move(tags: dict[str, str], live_version: str | None) -> LiveMove | None:
    """
    Return the Live move when it names the Alias primary.

    Args:
        tags: The Function's tags.
        live_version: The Version the live Alias points at, or ``None``.

    Returns:
        The record when it parses and its Version is ``live_version``.
        An unparseable value is ``None``.

    """
    move = parse_live_move(tags)
    if move is None or live_version is None:
        return None
    if _qualifier(move.version_arn) != live_version:
        return None
    return move


def _text(exc: Exception) -> str:
    """
    Return the text to put on a Function's error row.

    Args:
        exc: The failure from one Function's read.

    Returns:
        The AWS error message when the exception carries one, otherwise
        ``str(exc)``.

    """
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        error = response.get("Error")
        if isinstance(error, dict):
            message = error.get("Message")
            if message:
                return str(message)
    return str(exc)
