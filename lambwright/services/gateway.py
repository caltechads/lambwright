"""The Lambda calls lambwright makes, behind an interface so tests can fake them."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Literal, NoReturn, Protocol

from lambwright.models.inspection import (
    SecretRead,
    VersionFact,
    VersionListing,
    VersionView,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from lambwright.exc import StateAccessError
    from lambwright.models.config import FunctionSpec


@dataclass(frozen=True)
class AliasState:
    """Where an Alias points."""

    #: The Version the Alias points at.
    version: str
    #: Extra Versions and their traffic weight (0-1); empty unless shifting.
    routing: dict[str, float] = field(default_factory=dict)
    #: The RevisionId from the last read or write; empty when Lambda sent none.
    revision: str = ""
    #: The Alias ARN; empty when it was not read.
    arn: str = ""


#: Colon-separated parts in ``arn:aws:lambda:region:account:function:name``.
FUNCTION_ARN_PARTS = 7

#: Index of the ``function`` segment in a split ARN.
FUNCTION_ARN_TYPE = 5


def unqualified_function_arn(arn: str) -> str:
    """
    Drop a version or alias qualifier from a function ARN.

    Args:
        arn: A function ARN, with or without a qualifier.

    Returns:
        The first seven parts when ``arn`` is a qualified function ARN;
        ``arn`` unchanged otherwise.

    """
    parts = arn.split(":")
    if len(parts) > FUNCTION_ARN_PARTS and parts[FUNCTION_ARN_TYPE] == "function":
        return ":".join(parts[:FUNCTION_ARN_PARTS])
    return arn


@dataclass(frozen=True)
class LiveConfiguration:
    """What ``$LATEST`` of a Function is configured with now."""

    #: The Version read; ``$LATEST``.
    version: str
    #: The Image URI. ``get_live_configuration`` leaves this ``None``; the URI
    #: is on ``Code``, which that read does not return.
    image_uri: str | None
    #: The container command override.
    command: list[str]
    #: Memory in MB.
    memory: int
    #: Timeout in seconds.
    timeout: int
    #: Ephemeral storage in MB.
    ephemeral_storage: int
    #: Environment variables.
    environment: dict[str, str]
    #: Subnet IDs of the VPC binding; empty when the Function is not bound.
    subnets: list[str] = field(default_factory=list)
    #: Security group IDs of the VPC binding; empty when not bound.
    security_groups: list[str] = field(default_factory=list)


class LambdaGateway(Protocol):
    """What the services need from Lambda."""

    def update_code(self, function_name: str, image_uri: str) -> None:
        """Point ``$LATEST`` at an Image."""

    def update_configuration(self, spec: FunctionSpec, *, send_vpc: bool) -> None:
        """
        Set command, memory, timeout, ephemeral storage and environment.

        Args:
            spec: The Function for the Environment.

        Keyword Args:
            send_vpc: Also send ``VpcConfig``: the binding in ``spec.vpc``, or two
                empty lists to unbind when ``spec.vpc`` is ``None``.

        """

    def wait_updated(self, function_name: str, *, vpc_change: bool = False) -> None:
        """
        Block until the last update of ``$LATEST`` succeeded.

        Args:
            function_name: The Lambda function name.

        Keyword Args:
            vpc_change: The update changed the VPC binding, which Lambda takes far
                longer to apply; wait up to ``Settings.vpc_wait_attempts`` polls.

        """

    def publish_version(self, function_name: str, description: str) -> str:
        """Publish ``$LATEST`` and return the new Version number."""

    def wait_version_active(self, function_name: str, version: str) -> None:
        """Block until a published Version is Active."""

    def get_alias(self, function_name: str, alias: str) -> AliasState:
        """
        Read an Alias.

        Args:
            function_name: The Lambda function name.
            alias: The Alias name.

        Returns:
            Where the Alias points, including its ARN and revision. A missing
            ``RevisionId`` is ``""``.

        """

    def set_alias(
        self,
        function_name: str,
        alias: str,
        version: str,
        routing: dict[str, float] | None = None,
        *,
        revision: str = "",
    ) -> str:
        """
        Point an Alias at a Version, with optional weighted routing.

        Args:
            function_name: The Lambda function name.
            alias: The Alias name.
            version: The Version the Alias points at.
            routing: Extra Version weights, or ``None`` to clear them.

        Keyword Args:
            revision: The ``RevisionId`` to send. Empty sends none.

        Raises:
            ConflictError: The Alias changed, so it was not updated.

        Returns:
            The ``RevisionId`` of the updated Alias.

        """

    def tag_keys(self, function_arn: str, tags: dict[str, str]) -> None:
        """
        Set the given tags on a Function, leaving every other tag alone.

        Args:
            function_arn: The Function ARN, with or without a qualifier.
            tags: The keys to set. No other key is sent.

        """

    def untag_keys(self, function_arn: str, keys: list[str]) -> None:
        """
        Remove the given tag keys from a Function.

        Args:
            function_arn: The Function ARN, with or without a qualifier.
            keys: The keys to remove. No other key is sent.

        """

    def list_tags(self, function_arn: str) -> dict[str, str]:
        """
        Read the tags on a Function.

        Args:
            function_arn: The Function ARN, with or without a qualifier.

        Returns:
            The tags. Empty when Lambda denies ``lambda:ListTags``.

        """

    def caller_arn(self) -> str | None:
        """
        Read the ARN of the credentials making this call.

        Returns:
            The caller ARN, or ``None`` when it cannot be read or is empty.

        """

    def list_versions(self, function_name: str) -> list[str]:
        """Return published Version numbers, ascending, without ``$LATEST``."""

    def function_exists(self, function_name: str) -> bool:
        """Say whether a Function exists."""

    def list_function_names(self, prefix: str) -> list[str]:
        """Return the names of Functions whose name starts with ``prefix``."""

    def update_status(self, function_name: str) -> str:
        """Return ``LastUpdateStatus`` of ``$LATEST``; empty if Lambda reports none."""

    def get_live_configuration(self, function_name: str) -> LiveConfiguration:
        """Read ``$LATEST``'s configuration; ``LookupError`` if no such Function."""

    def get_environment(self, function_name: str, alias: str) -> dict[str, str]:
        """
        Read the variables of the Version an Alias points to.

        Args:
            function_name: The Lambda function name.
            alias: The Alias name.

        Returns:
            The variables; ``LookupError`` if the Function or Alias is missing.

        """


class BotocraftGateway:
    """
    ``LambdaGateway`` over botocraft.

    Args:
        profile: AWS profile.
        region: AWS region.
        vpc_wait_attempts: Most polls to wait after a VPC binding change;
            ``None`` reads ``Settings().vpc_wait_attempts`` when the wait starts.

    """

    def __init__(
        self, profile: str, region: str, vpc_wait_attempts: int | None = None
    ) -> None:
        """Bind botocraft's managers to a session for the Environment."""
        import boto3  # noqa: PLC0415
        from botocraft.services.lambda_ import LambdaAlias, LambdaFunction  # noqa: PLC0415

        session = boto3.Session(profile_name=profile, region_name=region)
        #: Session for the caller identity and the Lambda tag client.
        self._session = session
        self._fns = LambdaFunction.objects.using(session)
        self._aliases = LambdaAlias.objects.using(session)
        #: Lambda client for tag calls. ``LambdaFunction.Tags`` is not assigned.
        self._lambda = session.client("lambda")
        #: Most polls after a VPC binding change; ``None`` defers to ``Settings``.
        self._vpc_wait_attempts = vpc_wait_attempts

    def _fn(self, function_name: str):
        response = self._fns.get(function_name)
        if response is None:
            msg = f"function {function_name} does not exist (has Terraform created it?)"
            raise LookupError(msg)
        return response.Configuration

    def _alias(self, function_name: str, alias: str):
        from botocore.exceptions import ClientError  # noqa: PLC0415

        try:
            found = self._aliases.get(function_name, alias)
        except ClientError as err:
            if err.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                raise
            found = None
        if found is None:
            msg = f"alias {alias} does not exist on {function_name}"
            raise LookupError(msg)
        return found

    def update_code(self, function_name: str, image_uri: str) -> None:
        """Point ``$LATEST`` at an Image."""
        self._fns.update_code(function_name, image_uri)

    def configuration_model(self, spec: FunctionSpec, *, send_vpc: bool):
        """
        Build the minimal model sent to ``update_function_configuration``.

        Only fields lambwright owns are set.  The model is never filled from a
        ``get``, because that would echo response-only fields (e.g. ``VpcConfig.VpcId``)
        that the API rejects.  Botocraft drops ``None`` fields, so the rest are
        left unchanged.  ``VpcConfig`` is set only when ``send_vpc``; a Function that
        was never bound never receives it.

        Args:
            spec: The Function for the Environment.

        Keyword Args:
            send_vpc: Send ``VpcConfig``: ``spec.vpc``'s binding, or two empty lists
                (an unbinding) when ``spec.vpc`` is ``None``.

        Returns:
            A ``LambdaFunction`` with only owned fields set.

        """
        from botocraft.services.lambda_ import (  # noqa: PLC0415
            LambdaEnvironment,
            LambdaEphemeralStorage,
            LambdaFunction,
            LambdaFunctionVpcConfig,
            LambdaImageConfig,
        )

        model = LambdaFunction(
            FunctionName=spec.function_name,
            Description=spec.description,
            MemorySize=spec.memory,
            Timeout=spec.timeout,
            EphemeralStorage=LambdaEphemeralStorage(Size=spec.ephemeral_storage),
            Environment=LambdaEnvironment(Variables=spec.environment),
            ImageConfig=LambdaImageConfig(Command=spec.command),
        )
        # botocraft defaults this to [], and update() sends any non-None value; an
        # empty list tells Lambda to remove the function's file systems.
        model.FileSystemConfigs = None  # type: ignore[assignment]
        if send_vpc:
            vpc = spec.vpc
            model.VpcConfig = LambdaFunctionVpcConfig(
                SubnetIds=list(vpc.subnets) if vpc else [],
                SecurityGroupIds=list(vpc.security_groups) if vpc else [],
            )
        return model

    def update_configuration(self, spec: FunctionSpec, *, send_vpc: bool) -> None:
        """
        Set command, memory, timeout, ephemeral storage and environment.

        Args:
            spec: The Function for the Environment.

        Keyword Args:
            send_vpc: Also send ``VpcConfig`` (a binding or an unbinding).

        Raises:
            ReleaseError: If ``send_vpc`` and Lambda refused the update; the message
                names the Function, ``vpc`` and the AWS error.

        """
        from botocore.exceptions import ClientError  # noqa: PLC0415

        from lambwright.exc import ReleaseError  # noqa: PLC0415

        model = self.configuration_model(spec, send_vpc=send_vpc)
        try:
            self._fns.update(model)
        except ClientError as err:
            if not send_vpc:
                raise
            error = err.response.get("Error", {})
            msg = (
                f"{spec.function_name}: vpc update failed: "
                f"{error.get('Code', '')}: {error.get('Message', '')}"
            )
            raise ReleaseError(msg) from err

    def wait_updated(self, function_name: str, *, vpc_change: bool = False) -> None:
        """
        Block until the last update of ``$LATEST`` succeeded.

        Args:
            function_name: The Lambda function name.

        Keyword Args:
            vpc_change: The update changed the VPC binding; allow up to
                ``vpc_wait_attempts`` polls instead of botocore's default.

        Raises:
            ReleaseError: If ``vpc_change`` and the update failed or the wait ran
                out; the message names the Function, ``vpc`` and Lambda's reason code
                and reason, or the waiter's own message when Lambda gave none.

        """
        fn = self._fn(function_name)
        if not vpc_change:
            fn.wait_until_updated()
            return
        from botocore.exceptions import WaiterError  # noqa: PLC0415

        from lambwright.exc import ReleaseError  # noqa: PLC0415
        from lambwright.settings import Settings  # noqa: PLC0415

        attempts = self._vpc_wait_attempts
        if attempts is None:
            attempts = Settings().vpc_wait_attempts
        try:
            fn.wait_until_updated(max_attempts=attempts)
        except WaiterError as err:
            code = getattr(err, "status_reason_code", None)
            reason = getattr(err, "status_reason", None)
            detail = ": ".join(d for d in (code, reason) if d) or str(err)
            msg = f"{function_name}: vpc update failed: {detail}"
            raise ReleaseError(msg) from err

    def publish_version(self, function_name: str, description: str) -> str:
        """Publish ``$LATEST`` and return the new Version number."""
        published = self._fns.publish_version(function_name, Description=description)
        return str(published.Version)

    def wait_version_active(self, function_name: str, version: str) -> None:
        """Block until a published Version is Active."""
        self._fn(function_name).wait_until_version_active(Qualifier=version)

    def get_alias(self, function_name: str, alias: str) -> AliasState:
        """
        Read an Alias.

        Args:
            function_name: The Lambda function name.
            alias: The Alias name.

        Returns:
            Where the Alias points, including its ARN and revision. A missing
            ``RevisionId`` is ``""``.

        """
        found = self._alias(function_name, alias)
        cfg = found.RoutingConfig
        weights = cfg.AdditionalVersionWeights if cfg else None
        return AliasState(
            str(found.FunctionVersion),
            dict(weights or {}),
            revision=found.RevisionId or "",
            arn=found.AliasArn or "",
        )

    def alias_model(
        self,
        function_name: str,
        alias: str,
        version: str,
        routing: dict[str, float] | None,
        *,
        revision: str = "",
    ):
        """
        Build the minimal model sent to ``update_alias``.

        Routing is always sent, as ``{}`` to clear it: omitting it would leave the
        old weights in place.  Unconfirmed against AWS whether ``{}`` is accepted.
        ``RevisionId`` is set only when ``revision`` is non-empty: botocraft
        forwards every field that is not ``None``, including an empty string.

        Args:
            function_name: The Lambda function name.
            alias: The Alias name.
            version: The Version the Alias points at.
            routing: Extra Version weights, or ``None`` to clear.

        Keyword Args:
            revision: The ``RevisionId`` to send. Empty leaves the field unset.

        Returns:
            A ``LambdaAlias`` with only the fields to send.

        """
        from botocraft.services.lambda_ import (  # noqa: PLC0415
            LambdaAlias,
            LambdaAliasRoutingConfig,
        )

        model = LambdaAlias(
            FunctionName=function_name,
            Name=alias,
            FunctionVersion=version,
            RoutingConfig=LambdaAliasRoutingConfig(
                AdditionalVersionWeights=routing or {}
            ),
        )
        if revision:
            model.RevisionId = revision
        return model

    def set_alias(
        self,
        function_name: str,
        alias: str,
        version: str,
        routing: dict[str, float] | None = None,
        *,
        revision: str = "",
    ) -> str:
        """
        Point an Alias at a Version, with optional weighted routing.

        The ``RevisionId`` sent is ``revision``, the one the caller is still
        acting on, not the revision just read to confirm the Alias exists.

        Args:
            function_name: The Lambda function name.
            alias: The Alias name.
            version: The Version the Alias points at.
            routing: Extra Version weights, or ``None`` to clear them.

        Keyword Args:
            revision: The ``RevisionId`` to send. Empty sends none.

        Raises:
            ConflictError: Lambda rejected the write because the Alias changed.
            LookupError: The Alias does not exist.

        Returns:
            The ``RevisionId`` Lambda assigned to the updated Alias.

        """
        from botocore.exceptions import ClientError  # noqa: PLC0415

        from lambwright.exc import ConflictError  # noqa: PLC0415

        self._alias(function_name, alias)  # fail clearly if it is missing
        try:
            updated = self._aliases.update(
                self.alias_model(
                    function_name, alias, version, routing, revision=revision
                )
            )
        except ClientError as err:
            code = err.response.get("Error", {}).get("Code")
            if code != "PreconditionFailedException":
                raise
            msg = f"{function_name}: live was changed, so it was not updated"
            raise ConflictError(msg) from err
        return updated.RevisionId or ""

    def tag_keys(self, function_arn: str, tags: dict[str, str]) -> None:
        """
        Set the given tags on a Function, leaving every other tag alone.

        A qualified ARN is cut to the unqualified Function ARN before the call.
        Only the keys in ``tags`` are sent.

        Args:
            function_arn: The Function ARN, with or without a qualifier.
            tags: The keys to set.

        Side Effects:
            Calls Lambda ``tag_resource``.

        Raises:
            ClientError: Lambda rejected the tag change.

        """
        self._lambda.tag_resource(
            Resource=unqualified_function_arn(function_arn),
            Tags=tags,
        )

    def untag_keys(self, function_arn: str, keys: list[str]) -> None:
        """
        Remove the given tag keys from a Function.

        A qualified ARN is cut to the unqualified Function ARN before the call.
        Only ``keys`` are sent.

        Args:
            function_arn: The Function ARN, with or without a qualifier.
            keys: The keys to remove.

        Side Effects:
            Calls Lambda ``untag_resource``.

        Raises:
            ClientError: Lambda rejected the tag removal.

        """
        self._lambda.untag_resource(
            Resource=unqualified_function_arn(function_arn),
            TagKeys=keys,
        )

    def list_tags(self, function_arn: str) -> dict[str, str]:
        """
        Read the tags on a Function.

        Args:
            function_arn: The Function ARN, with or without a qualifier.

        Returns:
            The tags. Empty when Lambda denies ``lambda:ListTags``.

        Raises:
            ClientError: The read failed for a reason other than
                ``AccessDeniedException``.

        """
        from botocore.exceptions import ClientError  # noqa: PLC0415

        try:
            found = self._lambda.list_tags(
                Resource=unqualified_function_arn(function_arn)
            )
        except ClientError as err:
            code = err.response.get("Error", {}).get("Code")
            if code != "AccessDeniedException":
                raise
            return {}
        return dict(found.get("Tags") or {})

    def caller_arn(self) -> str | None:
        """
        Read the ARN of the credentials making this call.

        Returns:
            The ``Arn`` from ``GetCallerIdentity``, or ``None`` when the call
            fails or the ARN is empty.

        """
        from botocore.exceptions import BotoCoreError, ClientError  # noqa: PLC0415
        from botocraft.services.sts import CallerIdentity  # noqa: PLC0415

        try:
            identity = CallerIdentity.objects.using(self._session).get()
        except (ClientError, BotoCoreError):
            return None
        if identity is None or not identity.Arn:
            return None
        return identity.Arn

    def list_versions(self, function_name: str) -> list[str]:
        """Return published Version numbers, ascending, without ``$LATEST``."""
        found = [
            int(v.Version)
            for v in self._fns.versions(function_name)
            if v.Version and v.Version != "$LATEST"
        ]
        return [str(n) for n in sorted(found)]

    def list_version_facts(self, function_name: str) -> VersionListing:
        """
        List published Versions and the time each was published.

        ``list_versions`` stays number-only. This read keeps ``LastModified``.

        Args:
            function_name: The Lambda function name.

        Side Effects:
            Calls Lambda ``ListVersionsByFunction``.

        Raises:
            ValueError: A published Version's ``LastModified`` is not a timestamp.

        Returns:
            Published Versions, without ``$LATEST``, and the Function ARN.
            The order is Lambda's order.

        """
        versions: list[VersionFact] = []
        function_arn = ""
        for item in self._fns.versions(function_name):
            if item.FunctionArn:
                function_arn = unqualified_function_arn(str(item.FunctionArn))
            if not item.Version or item.Version == "$LATEST":
                continue
            versions.append(
                VersionFact(str(item.Version), _published(str(item.LastModified)))
            )
        return VersionListing(tuple(versions), function_arn)

    def function_exists(self, function_name: str) -> bool:
        """Say whether a Function exists."""
        from botocore.exceptions import ClientError  # noqa: PLC0415

        try:
            found = self._fns.get(function_name)
        except ClientError as err:
            if err.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
                return False
            raise
        return found is not None and found.Configuration is not None

    def list_function_names(self, prefix: str) -> list[str]:
        """Return the names of Functions whose name starts with ``prefix``."""
        return sorted(
            str(fn.FunctionName)
            for fn in self._fns.list()
            if fn.FunctionName and fn.FunctionName.startswith(prefix)
        )

    def update_status(self, function_name: str) -> str:
        """Return ``LastUpdateStatus`` of ``$LATEST``; empty if Lambda reports none."""
        return str(self._fn(function_name).LastUpdateStatus or "")

    def get_live_configuration(self, function_name: str) -> LiveConfiguration:
        """
        Read ``$LATEST``'s configuration.

        Args:
            function_name: The Lambda function name.

        Returns:
            The fields Release sets.  ``image_uri`` is ``None``: this read returns
            ``Configuration`` and does not include ``Code``.

        Raises:
            LookupError: If the Function does not exist.

        """
        fn = self._fn(function_name)
        image = fn.ImageConfigResponse
        command = image.ImageConfig.Command if image and image.ImageConfig else None
        storage = fn.EphemeralStorage
        variables = fn.Environment.Variables if fn.Environment else None
        vpc = fn.VpcConfig
        return LiveConfiguration(
            version=str(fn.Version),
            image_uri=None,
            command=list(command or []),
            memory=int(fn.MemorySize or 0),
            timeout=int(fn.Timeout or 0),
            ephemeral_storage=int(storage.Size) if storage and storage.Size else 512,
            environment=dict(variables or {}),
            subnets=list((vpc.SubnetIds if vpc else None) or []),
            security_groups=list((vpc.SecurityGroupIds if vpc else None) or []),
        )

    def get_environment(self, function_name: str, alias: str) -> dict[str, str]:
        """
        Read the environment variables of the Version an Alias points to.

        Args:
            function_name: The Lambda function name.
            alias: The Alias name.

        Returns:
            The variables; empty if the Version has none.

        Raises:
            LookupError: If the Function or the Alias does not exist.

        """
        version = str(self._alias(function_name, alias).FunctionVersion)
        response = self._fns.get(function_name, Qualifier=version)
        if response is None or response.Configuration is None:
            msg = f"version {version} of {function_name} does not exist"
            raise LookupError(msg)
        fn = response.Configuration
        variables = fn.Environment.Variables if fn.Environment else None
        return dict(variables or {})

    def get_version_view(self, function_name: str, number: str) -> VersionView:
        """
        Read one Version's image and configuration.

        Args:
            function_name: The Lambda function name.
            number: The published Version number.

        Side Effects:
            Calls Lambda ``GetFunction`` for that Version.

        Returns:
            The image and configuration. ``error`` is set when the Version
            cannot be read. ``Code.Location`` is not read.

        """
        from botocore.exceptions import ClientError  # noqa: PLC0415

        try:
            response = self._fns.get(function_name, Qualifier=number)
        except ClientError as err:
            return VersionView(error=_aws_message(err))
        if response is None or response.Configuration is None:
            return VersionView(
                error=f"version {number} of {function_name} does not exist"
            )
        return _version_view(response.Configuration, response.Code)


def _published(value: str) -> datetime:
    """
    Parse a Lambda ``LastModified`` timestamp.

    Args:
        value: ``YYYY-MM-DDTHH:MM:SS.fff+0000``, as Lambda sends it.

    Raises:
        ValueError: ``value`` is not a timestamp, or it has no timezone.

    Returns:
        The same moment as an aware UTC time.

    """
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        msg = f"LastModified {value!r} has no timezone"
        raise ValueError(msg)
    return parsed.astimezone(timezone.utc)


def _aws_message(err: BaseException) -> str:
    """
    Return the message Lambda put on a client error.

    Args:
        err: The error from botocore.

    Returns:
        ``Error.Message`` when it is present, otherwise ``str(err)``.

    """
    response = getattr(err, "response", None)
    if isinstance(response, dict):
        error = response.get("Error")
        if isinstance(error, dict):
            message = error.get("Message")
            if message:
                return str(message)
    return str(err)


def _version_view(configuration: Any, code: Any) -> VersionView:
    """
    Copy the image and configuration off a GetFunction response.

    Args:
        configuration: The ``Configuration`` member.
        code: The ``Code`` member, or ``None``.

    Returns:
        The view. ``Code.Location`` is not read.

    """
    image = configuration.ImageConfigResponse
    command = image.ImageConfig.Command if image and image.ImageConfig else None
    storage = configuration.EphemeralStorage
    if configuration.Environment is None:
        variables = None
    else:
        variables = configuration.Environment.Variables
    vpc = configuration.VpcConfig
    resolved = ""
    raw = ""
    if code is not None:
        resolved = code.ResolvedImageUri or ""
        raw = code.ImageUri or ""
    size = int(storage.Size) if storage and storage.Size else 512
    return VersionView(
        resolved_image_uri=resolved,
        image_uri=raw,
        description=configuration.Description or "",
        command=tuple(command or ()),
        memory=int(configuration.MemorySize or 0),
        timeout=int(configuration.Timeout or 0),
        ephemeral_storage=size,
        subnets=tuple(vpc.SubnetIds or ()) if vpc else (),
        security_groups=tuple(vpc.SecurityGroupIds or ()) if vpc else (),
        environment=dict(variables or {}),
    )


_ECR_IMAGE = re.compile(
    r"(?P<account>\d{12})\.dkr\.ecr\.[a-z0-9-]+\.amazonaws\.com(?:\.cn)?"
    r"/(?P<repository>[^@:\s]+):(?P<tag>[^@:/\s]+)"
)


def parse_ecr_image(image: str) -> tuple[str, str, str]:
    """
    Split an ECR image reference into account, repository and tag.

    Args:
        image: ``<12-digit-account>.dkr.ecr.<region>.amazonaws.com/<repository>:<tag>``;
            the repository may contain slashes.

    Returns:
        ``(registry_id, repository, tag)``.

    Raises:
        ConfigurationError: If ``image`` is untagged, a digest, not an ECR host, or
            has no repository.

    """
    from lambwright.exc import ConfigurationError  # noqa: PLC0415

    match = _ECR_IMAGE.fullmatch(image)
    if match is None:
        msg = (
            f"image {image!r} is not a tagged ECR image reference "
            "(<account>.dkr.ecr.<region>.amazonaws.com/<repository>:<tag>)"
        )
        raise ConfigurationError(msg)
    return match["account"], match["repository"], match["tag"]


class EcrGateway(Protocol):
    """What Preflight needs from ECR."""

    def tag_exists(self, image: str) -> bool:
        """Say whether an Image ``repository:tag`` exists."""


class BotocraftEcrGateway:
    """
    ``EcrGateway`` over botocraft's ``ECRImage``.

    Needs the IAM action ``ecr:BatchGetImage`` (botocraft reads images with
    ``batch_get_image``), not ``ecr:DescribeImages``.

    Args:
        profile: AWS profile.
        region: AWS region.

    """

    def __init__(self, profile: str, region: str) -> None:
        """Bind botocraft's ECR manager to a session for the Environment."""
        import boto3  # noqa: PLC0415
        from botocraft.services.ecr import ECRImage  # noqa: PLC0415

        session = boto3.Session(profile_name=profile, region_name=region)
        self._images = ECRImage.objects.using(session)

    def tag_exists(self, image: str) -> bool:
        """
        Say whether the tag exists in ECR.

        Args:
            image: ``<account>.dkr.ecr.<region>.amazonaws.com/<repository>:<tag>``.

        Returns:
            ``True`` if the tag resolves to an Image; ``False`` if ECR reports it
            missing.

        Raises:
            ConfigurationError: If ``image`` is not a tagged ECR image reference.

        """
        from botocraft.services.ecr import ImageIdentifier  # noqa: PLC0415

        _, repository, tag = parse_ecr_image(image)
        # botocraft's ECRImageManager.get takes no registryId, so an image from
        # another account's registry is looked up in the session's own registry.
        found = self._images.get(repository, ImageIdentifier(imageTag=tag))
        return found is not None


#: The Alias whose alarms gate a gradual Promote.
ALARM_ALIAS = "live"

#: The ``AWS/Lambda`` metrics whose alarms are looked up.
ALARM_METRICS = ("Errors", "Throttles", "Duration")


@dataclass(frozen=True)
class AliasAlarm:
    """A CloudWatch metric alarm on the ``live`` Alias of a Function."""

    #: The alarm name.
    name: str
    #: ``OK``, ``ALARM`` or ``INSUFFICIENT_DATA``.
    state: str
    #: The evaluation period in seconds, if known.
    period: int | None
    #: How many periods are evaluated, if known.
    evaluation_periods: int | None

    @property
    def window(self) -> int:
        """
        Give the seconds the alarm needs to evaluate once.

        Returns:
            The period times the evaluation periods; ``0`` if either is unknown.

        """
        return (self.period or 0) * (self.evaluation_periods or 0)


class CloudWatchGateway(Protocol):
    """What a gradual Promote needs from CloudWatch."""

    def alias_alarms(self, function_name: str) -> list[AliasAlarm]:
        """
        Return the metric alarms on the ``live`` Alias of a Function.

        Args:
            function_name: The Lambda function name.

        """


class BotocraftCloudWatchGateway:
    """
    ``CloudWatchGateway`` over botocraft's ``MetricAlarm``.

    Needs the IAM action ``cloudwatch:DescribeAlarmsForMetric``. It finds metric
    alarms only (not composite alarms), and a dimension match is exact: an alarm
    is found only if its dimensions are exactly ``FunctionName`` and ``Resource``.

    The session is built on first use, not in the constructor, so building the
    gateway never fails for a missing AWS profile.

    Args:
        profile: AWS profile.
        region: AWS region.

    """

    def __init__(self, profile: str, region: str) -> None:
        """
        Remember the profile and region; connect on first use.

        Args:
            profile: AWS profile.
            region: AWS region.

        """
        #: AWS profile.
        self._profile = profile
        #: AWS region.
        self._region = region
        #: botocraft's alarm manager; ``None`` until the first read.
        self._alarms: Any = None

    def alias_alarms(self, function_name: str) -> list[AliasAlarm]:
        """
        Return the metric alarms on the ``live`` Alias of a Function.

        Looks up ``AWS/Lambda`` ``Errors``, ``Throttles`` and ``Duration`` with
        the dimensions ``FunctionName=<function>`` and
        ``Resource=<function>:live``, and merges the results by alarm name.

        Args:
            function_name: The Lambda function name.

        Returns:
            The alarms sorted by name; empty when there are none.

        Raises:
            AlarmReadError: If CloudWatch or botocore reports an error.

        """
        from botocore.exceptions import BotoCoreError, ClientError  # noqa: PLC0415
        from botocraft.services.cloudwatch import CloudWatchDimension  # noqa: PLC0415

        from lambwright.exc import AlarmReadError  # noqa: PLC0415

        dimensions = [
            CloudWatchDimension(Name="FunctionName", Value=function_name),
            CloudWatchDimension(
                Name="Resource", Value=f"{function_name}:{ALARM_ALIAS}"
            ),
        ]
        found: dict[str, AliasAlarm] = {}
        try:
            alarms = self._manager()
            for metric in ALARM_METRICS:
                for a in alarms.list_for_metric(
                    metric, "AWS/Lambda", Dimensions=dimensions
                ):
                    name = str(a.AlarmName or "")
                    found[name] = AliasAlarm(
                        name=name,
                        state=a.StateValue or "INSUFFICIENT_DATA",
                        period=a.Period,
                        evaluation_periods=a.EvaluationPeriods,
                    )
        except ClientError as err:
            detail = err.response.get("Error", {})
            raise AlarmReadError(
                detail.get("Code", "ClientError"), detail.get("Message", str(err))
            ) from err
        except BotoCoreError as err:
            raise AlarmReadError(type(err).__name__, str(err)) from err
        return [found[name] for name in sorted(found)]

    def _manager(self) -> Any:
        """
        Return botocraft's alarm manager, building the session on first use.

        Returns:
            The ``MetricAlarm`` manager bound to the session.

        """
        if self._alarms is None:
            import boto3  # noqa: PLC0415
            from botocraft.services.cloudwatch import MetricAlarm  # noqa: PLC0415

            session = boto3.Session(
                profile_name=self._profile, region_name=self._region
            )
            self._alarms = MetricAlarm.objects.using(session)
        return self._alarms


class StateGateway(Protocol):
    """What the Lookups need from S3."""

    def read(
        self, bucket: str, key: str, profile: str | None, region: str | None
    ) -> bytes:
        """Return the bytes of one S3 object."""


#: The kind of failure for each AWS error code.  S3 answers a missing key with
#: ``AccessDenied`` when the caller lacks ``s3:ListBucket``, so both share a kind.
_KIND_BY_CODE: dict[str, Literal["expired", "no_bucket", "no_key_or_denied"]] = {
    "ExpiredToken": "expired",
    "ExpiredTokenException": "expired",
    "RequestExpired": "expired",
    "NoSuchBucket": "no_bucket",
    "AccessDenied": "no_key_or_denied",
    "NoSuchKey": "no_key_or_denied",
    "403": "no_key_or_denied",
}
#: Shapes of an access key id, a secret key and a session token; masked before an
#: AWS error text is kept.
_SECRET_SHAPES = (
    re.compile(r"\b(?:AKIA|ASIA|AIDA|AROA)[A-Z0-9]{12,}\b"),
    re.compile(r"(?<![A-Za-z0-9/+=])[A-Za-z0-9/+=]{40}(?![A-Za-z0-9/+=])"),
    re.compile(r"\b(?:FQoG|IQo)[A-Za-z0-9/+=_-]+"),
    re.compile(r"\S{100,}"),
)


class BotocraftStateGateway:
    """``StateGateway`` over botocraft's ``S3Object``."""

    @staticmethod
    def _detail(err: Exception) -> str:
        """
        Describe an unexpected AWS error without any secret.

        Args:
            err: The botocore error.

        Returns:
            For a ``ClientError``, its code and message with anything shaped like
            a key id, secret key or token masked; for any other botocore error,
            only its class name (and provider), never its text.

        """
        error = (getattr(err, "response", None) or {}).get("Error", {})
        if not error.get("Code"):
            provider = getattr(err, "provider", None)
            name = type(err).__name__
            return f"{name} (provider {provider})" if provider else name
        text = f"{error['Code']}: {error.get('Message', '')}"
        for pattern in _SECRET_SHAPES:
            text = pattern.sub("***", text)
        return text

    @classmethod
    def _classify(cls, err: Exception) -> StateAccessError:
        """
        Map a botocore error to the kind of state failure.

        Args:
            err: The botocore error.

        Returns:
            The ``StateAccessError`` to raise; its detail never holds a credential.

        """
        from botocore.exceptions import (  # noqa: PLC0415
            NoCredentialsError,
            ProfileNotFound,
            SSOTokenLoadError,
            TokenRetrievalError,
            UnauthorizedSSOTokenError,
        )

        from lambwright.exc import StateAccessError  # noqa: PLC0415

        if isinstance(err, ProfileNotFound):
            return StateAccessError("no_profile", "profile not configured")
        if isinstance(err, NoCredentialsError):
            return StateAccessError("no_credentials", "no credentials found")
        if isinstance(
            err, UnauthorizedSSOTokenError | SSOTokenLoadError | TokenRetrievalError
        ):
            return StateAccessError("sso_expired", type(err).__name__)
        code = getattr(err, "response", {}).get("Error", {}).get("Code", "")
        kind = _KIND_BY_CODE.get(code)
        if kind is None:
            return StateAccessError("other", cls._detail(err))
        return StateAccessError(kind, code)

    def read(
        self, bucket: str, key: str, profile: str | None, region: str | None
    ) -> bytes:
        """
        Read one S3 object; ``profile`` ``None`` means the default credential chain.

        Args:
            bucket: The bucket name.
            key: The object key.
            profile: AWS profile, or ``None`` for the default chain.
            region: AWS region, or ``None`` for the default.

        Returns:
            The object body.

        Raises:
            StateAccessError: If the session cannot be built, or S3 refuses or
                cannot find the object.

        """
        import boto3  # noqa: PLC0415
        from botocore.exceptions import BotoCoreError, ClientError  # noqa: PLC0415
        from botocraft.services.s3 import S3Object  # noqa: PLC0415

        try:
            session = boto3.Session(profile_name=profile, region_name=region)
            obj = S3Object(BucketName=bucket, Key=key)
            obj.set_session(session)
            body = obj.contents().Body
            return body.read() if body is not None else b""
        except (ClientError, BotoCoreError) as err:
            raise self._classify(err) from None


@dataclass(frozen=True)
class StoredParameter:
    """A SecureString Parameter as read from Parameter Store."""

    #: The decrypted value; kept out of ``repr`` so it never reaches a log.
    value: str = field(repr=False)
    #: The Parameter Store version number.
    version: int


class ParameterGateway(Protocol):
    """What the Secret services need from SSM Parameter Store."""

    def get(self, name: str) -> StoredParameter | None:
        """
        Read a decrypted Parameter.

        Args:
            name: The Parameter name.

        Returns:
            The value and version, or ``None`` if it does not exist.

        """

    def get_version(self, name: str, version: int) -> StoredParameter | None:
        """
        Read a decrypted Parameter at an exact version.

        Args:
            name: The Parameter name.
            version: The version number.

        Returns:
            The value and version, or ``None`` if that version does not exist.

        """

    def reveal_value(self, name: str, version: int | None) -> SecretRead:
        """
        Read one decrypted Parameter, or the text of why that read failed.

        Args:
            name: The Parameter name.
            version: The pinned version, or ``None`` for an unpinned path.

        Returns:
            The decrypted value with ``failed`` false, or the error text with
            ``failed`` true. This does not raise ``ConfigurationError``.

        """

    def put(self, name: str, value: str, kms_key_arn: str) -> int:
        """
        Create or overwrite a SecureString under a KMS key.

        Args:
            name: The Parameter name.
            value: The secret value.
            kms_key_arn: The KMS key that encrypts the value.

        Returns:
            The new version number.

        """

    def delete(self, name: str) -> None:
        """
        Delete a Parameter.

        Args:
            name: The Parameter name.

        """


class LazyParameterGateway:
    """
    A ``ParameterGateway`` that builds the real one on first use.

    A Release only reads Parameter Store when a Function has an ``ssm:``
    reference, so no session for it is made otherwise.

    Args:
        factory: Builds the real gateway.

    """

    def __init__(self, factory: Callable[[], ParameterGateway]) -> None:
        """
        Hold the factory; build nothing yet.

        Args:
            factory: Builds the real gateway.

        """
        #: Builds the real gateway.
        self._factory = factory
        #: The real gateway, once built.
        self._inner: ParameterGateway | None = None

    def _gateway(self) -> ParameterGateway:
        """
        Build the real gateway the first time it is needed.

        Returns:
            The real gateway.

        """
        if self._inner is None:
            self._inner = self._factory()
        return self._inner

    def get(self, name: str) -> StoredParameter | None:
        """
        Read a decrypted Parameter.

        Args:
            name: The Parameter name.

        Returns:
            The value and version, or ``None`` if it does not exist.

        """
        return self._gateway().get(name)

    def get_version(self, name: str, version: int) -> StoredParameter | None:
        """
        Read a decrypted Parameter at an exact version.

        Args:
            name: The Parameter name.
            version: The version number.

        Returns:
            The value and version, or ``None`` if that version does not exist.

        """
        return self._gateway().get_version(name, version)

    def reveal_value(self, name: str, version: int | None) -> SecretRead:
        """
        Read one decrypted Parameter, or the text of why that read failed.

        Args:
            name: The Parameter name.
            version: The pinned version, or ``None`` for an unpinned path.

        Returns:
            The decrypted value with ``failed`` false, or the error text with
            ``failed`` true.

        """
        return self._gateway().reveal_value(name, version)

    def put(self, name: str, value: str, kms_key_arn: str) -> int:
        """
        Create or overwrite a SecureString under a KMS key.

        Args:
            name: The Parameter name.
            value: The secret value.
            kms_key_arn: The KMS key that encrypts the value.

        Returns:
            The new version number.

        """
        return self._gateway().put(name, value, kms_key_arn)

    def delete(self, name: str) -> None:
        """
        Delete a Parameter.

        Args:
            name: The Parameter name.

        """
        self._gateway().delete(name)


class BotocraftParameterGateway:
    """
    ``ParameterGateway`` over botocraft's ``Parameter``.

    Needs ``ssm:GetParameters``, ``ssm:PutParameter`` and ``ssm:DeleteParameter``;
    botocraft's ``get`` is not used because it also calls
    ``ssm:ListTagsForResource``.

    Args:
        profile: AWS profile.
        region: AWS region.

    """

    def __init__(self, profile: str, region: str) -> None:
        """
        Bind botocraft's Parameter manager to a session for the Environment.

        Args:
            profile: AWS profile.
            region: AWS region.

        """
        import boto3  # noqa: PLC0415
        from botocraft.services.ssm import Parameter  # noqa: PLC0415

        session = boto3.Session(profile_name=profile, region_name=region)
        #: botocraft's manager for SSM Parameters.
        self._params = Parameter.objects.using(session)

    @staticmethod
    def parameter_model(name: str, value: str):
        """
        Build the minimal model sent to ``put_parameter``.

        Args:
            name: The Parameter name.
            value: The secret value.

        Returns:
            A ``Parameter`` of type ``SecureString`` with nothing else set.

        """
        from botocraft.services.ssm import Parameter  # noqa: PLC0415

        return Parameter(Name=name, Value=value, Type="SecureString")

    @staticmethod
    def _fail(action: str, name: str, err: Exception) -> NoReturn:
        """
        Raise a ``ConfigurationError`` for an AWS error, never echoing a value.

        Args:
            action: What was attempted (``read``, ``write`` or ``delete``).
            name: The Parameter name.
            err: The botocore error.

        Raises:
            ConfigurationError: Always; names the Parameter and the AWS error code.

        """
        from lambwright.exc import ConfigurationError  # noqa: PLC0415

        code = getattr(err, "response", {}).get("Error", {}).get("Code", "")
        msg = f"cannot {action} parameter {name}: {code or type(err).__name__}"
        raise ConfigurationError(msg) from None

    def _read(self, selector: str, name: str) -> StoredParameter | None:
        """
        Read one Parameter by name, or by ``name:version``.

        Args:
            selector: What SSM is asked for: ``name`` or ``name:version``.
            name: The Parameter name, for error text.

        Returns:
            The value and version, or ``None`` if there is no such Parameter.

        Raises:
            ConfigurationError: If SSM refuses the read.

        """
        from botocore.exceptions import BotoCoreError, ClientError  # noqa: PLC0415

        try:
            found = self._params.get_many([selector], WithDecryption=True)
        except ClientError as err:
            if err.response.get("Error", {}).get("Code") == "ParameterNotFound":
                return None
            self._fail("read", name, err)
        except BotoCoreError as err:
            self._fail("read", name, err)
        params = list(found or [])  # type: ignore[arg-type]
        if not params:
            return None
        return StoredParameter(
            value=str(params[0].Value), version=int(params[0].Version)
        )

    def get(self, name: str) -> StoredParameter | None:
        """
        Read a decrypted Parameter.

        Args:
            name: The Parameter name.

        Returns:
            The value and version, or ``None`` if the Parameter does not exist.

        Raises:
            ConfigurationError: If SSM refuses the read.

        """
        return self._read(name, name)

    def get_version(self, name: str, version: int) -> StoredParameter | None:
        """
        Read a decrypted Parameter at an exact version.

        Args:
            name: The Parameter name.
            version: The version number.

        Returns:
            The value and version, or ``None`` if that version does not exist.

        Raises:
            ConfigurationError: If SSM refuses the read.

        """
        return self._read(f"{name}:{version}", name)

    def reveal_value(self, name: str, version: int | None) -> SecretRead:
        """
        Read one decrypted Parameter, or the text of why that read failed.

        Calls the SSM client's ``get_parameters`` with ``WithDecryption``.
        A missing path and a missing version stay distinct, and this never
        raises ``ConfigurationError``. ``failed`` is true for every error text.

        Args:
            name: The Parameter name.
            version: The pinned version, or ``None`` for an unpinned path.

        Returns:
            The decrypted value, or ``Parameter does not exist.``,
            ``Parameter version {n} does not exist.``, or the AWS error's
            ``Error.Message`` unchanged.

        """
        from botocore.exceptions import ClientError  # noqa: PLC0415

        selector = name if version is None else f"{name}:{version}"
        try:
            body = self._params.client.get_parameters(
                Names=[selector],
                WithDecryption=True,
            )
        except ClientError as err:
            return _reveal_client_error(err)
        return _reveal_body(body, selector, version)

    def put(self, name: str, value: str, kms_key_arn: str) -> int:
        """
        Create the Parameter, or overwrite it, encrypted under ``kms_key_arn``.

        Args:
            name: The Parameter name.
            value: The secret value.
            kms_key_arn: The KMS key that encrypts the value.

        Returns:
            The new version number.

        Raises:
            ConfigurationError: If SSM refuses the write.

        """
        from botocore.exceptions import BotoCoreError, ClientError  # noqa: PLC0415

        exists = self.get(name) is not None
        model = self.parameter_model(name, value)
        try:
            # ``create`` cannot send ``Overwrite``; ``update`` can, for both cases.
            return int(self._params.update(model, KeyId=kms_key_arn, Overwrite=exists))
        except (ClientError, BotoCoreError) as err:
            self._fail("write", name, err)

    def delete(self, name: str) -> None:
        """
        Delete a Parameter.

        Args:
            name: The Parameter name.

        Raises:
            ConfigurationError: If SSM refuses the delete.

        """
        from botocore.exceptions import BotoCoreError, ClientError  # noqa: PLC0415

        try:
            self._params.delete(name)
        except (ClientError, BotoCoreError) as err:
            self._fail("delete", name, err)


def _missing_parameter(version: int | None) -> str:
    """
    Return the error for a Parameter or a Parameter version that is absent.

    Args:
        version: The pinned version, or ``None`` when the path itself is absent.

    Returns:
        ``Parameter does not exist.`` when ``version`` is ``None``, otherwise
        ``Parameter version {n} does not exist.``

    """
    if version is None:
        return "Parameter does not exist."
    return f"Parameter version {version} does not exist."


def _reveal_client_error(err: Exception) -> SecretRead:
    """
    Return an SSM error from ``get_parameters`` as a failed read.

    Args:
        err: The botocore ``ClientError``.

    Returns:
        ``Parameter does not exist.`` for ``ParameterNotFound``, otherwise
        that error's ``Error.Message`` unchanged. ``failed`` is true.

    """
    response = getattr(err, "response", None)
    error = response.get("Error", {}) if isinstance(response, dict) else {}
    if not isinstance(error, dict):
        return SecretRead("", failed=True)
    if error.get("Code") == "ParameterNotFound":
        return SecretRead("Parameter does not exist.", failed=True)
    message = error.get("Message")
    if isinstance(message, str):
        return SecretRead(message, failed=True)
    return SecretRead("", failed=True)


def _reveal_body(body: Any, selector: str, version: int | None) -> SecretRead:
    """
    Return the decrypted value, or the error named by ``InvalidParameters``.

    Args:
        body: The ``get_parameters`` response.
        selector: The name, or ``name:version``, sent in ``Names``.
        version: The pinned version, or ``None`` for an unpinned path.

    Returns:
        The decrypted value with ``failed`` false, or the short error for a
        missing path or version with ``failed`` true.

    """
    invalid = body.get("InvalidParameters") or []
    if selector in invalid:
        return SecretRead(_missing_parameter(version), failed=True)
    parameters = body.get("Parameters") or []
    if not parameters:
        return SecretRead(_missing_parameter(version), failed=True)
    value = parameters[0].get("Value")
    if value is None:
        return SecretRead("", failed=False)
    return SecretRead(str(value), failed=False)
