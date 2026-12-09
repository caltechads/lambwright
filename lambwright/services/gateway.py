"""The Lambda calls lambwright makes, behind a small interface so tests can fake them."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from lambwright.models.config import FunctionSpec


@dataclass(frozen=True)
class AliasState:
    """Where an Alias points."""

    #: The Version the Alias points at.
    version: str
    #: Extra Versions and their traffic weight (0-1); empty unless shifting.
    routing: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class LiveConfiguration:
    """What ``$LATEST`` of a Function is configured with now."""

    #: The Version read; ``$LATEST``.
    version: str
    #: The Image URI, or ``None`` when botocraft cannot read it (it only exposes
    #: ``GetFunctionConfiguration``, which has no Image URI).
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


class LambdaGateway(Protocol):
    """What the services need from Lambda."""

    def update_code(self, function_name: str, image_uri: str) -> None:
        """Point ``$LATEST`` at an Image."""

    def update_configuration(self, spec: FunctionSpec) -> None:
        """Set command, memory, timeout, ephemeral storage and environment."""

    def wait_updated(self, function_name: str) -> None:
        """Block until the last update of ``$LATEST`` succeeded."""

    def publish_version(self, function_name: str, description: str) -> str:
        """Publish ``$LATEST`` and return the new Version number."""

    def wait_version_active(self, function_name: str, version: str) -> None:
        """Block until a published Version is Active."""

    def get_alias(self, function_name: str, alias: str) -> AliasState:
        """Read an Alias."""

    def set_alias(
        self,
        function_name: str,
        alias: str,
        version: str,
        routing: dict[str, float] | None = None,
    ) -> None:
        """Point an Alias at a Version, with optional weighted routing."""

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


class BotocraftGateway:
    """
    ``LambdaGateway`` over botocraft.

    Args:
        profile: AWS profile.
        region: AWS region.

    """

    def __init__(self, profile: str, region: str) -> None:
        """Bind botocraft's managers to a session for the Environment."""
        import boto3  # noqa: PLC0415
        from botocraft.services.lambda_ import LambdaAlias, LambdaFunction  # noqa: PLC0415

        session = boto3.Session(profile_name=profile, region_name=region)
        self._fns = LambdaFunction.objects.using(session)
        self._aliases = LambdaAlias.objects.using(session)

    def _fn(self, function_name: str):
        fn = self._fns.get(function_name)
        if fn is None:
            msg = f"function {function_name} does not exist (has Terraform created it?)"
            raise LookupError(msg)
        return fn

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

    def configuration_model(self, spec: FunctionSpec):  # noqa: ANN201
        """
        Build the minimal model sent to ``update_function_configuration``.

        Only fields lambwright owns are set.  The model is never filled from a
        ``get``, because that would echo response-only fields (e.g. ``VpcConfig.VpcId``)
        that the API rejects.  Botocraft drops ``None`` fields, so the rest are
        left unchanged.

        Args:
            spec: The Function for the Environment.

        Returns:
            A ``LambdaFunction`` with only owned fields set.

        """
        from botocraft.services.lambda_ import (  # noqa: PLC0415
            LambdaEnvironment,
            LambdaEphemeralStorage,
            LambdaFunction,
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
        return model

    def update_configuration(self, spec: FunctionSpec) -> None:
        """Set command, memory, timeout, ephemeral storage and environment."""
        self._fns.update(self.configuration_model(spec))

    def wait_updated(self, function_name: str) -> None:
        """Block until the last update of ``$LATEST`` succeeded."""
        self._fn(function_name).wait_until_updated()

    def publish_version(self, function_name: str, description: str) -> str:
        """Publish ``$LATEST`` and return the new Version number."""
        published = self._fns.publish_version(function_name, Description=description)
        return str(published.Version)

    def wait_version_active(self, function_name: str, version: str) -> None:
        """Block until a published Version is Active."""
        self._fn(function_name).wait_until_version_active(Qualifier=version)

    def get_alias(self, function_name: str, alias: str) -> AliasState:
        """Read an Alias."""
        found = self._alias(function_name, alias)
        cfg = found.RoutingConfig
        weights = cfg.AdditionalVersionWeights if cfg else None
        return AliasState(str(found.FunctionVersion), dict(weights or {}))

    def alias_model(  # noqa: ANN201
        self,
        function_name: str,
        alias: str,
        version: str,
        routing: dict[str, float] | None,
    ):
        """
        Build the minimal model sent to ``update_alias``.

        Routing is always sent, as ``{}`` to clear it: omitting it would leave the
        old weights in place.  Unconfirmed against AWS whether ``{}`` is accepted.

        Args:
            function_name: The Lambda function name.
            alias: The Alias name.
            version: The Version the Alias points at.
            routing: Extra Version weights, or ``None`` to clear.

        Returns:
            A ``LambdaAlias`` with only the fields to send.

        """
        from botocraft.services.lambda_ import (  # noqa: PLC0415
            LambdaAlias,
            LambdaAliasRoutingConfig,
        )

        return LambdaAlias(
            FunctionName=function_name,
            Name=alias,
            FunctionVersion=version,
            RoutingConfig=LambdaAliasRoutingConfig(
                AdditionalVersionWeights=routing or {}
            ),
        )

    def set_alias(
        self,
        function_name: str,
        alias: str,
        version: str,
        routing: dict[str, float] | None = None,
    ) -> None:
        """Point an Alias at a Version, with optional weighted routing."""
        self._alias(function_name, alias)  # fail clearly if it is missing
        self._aliases.update(self.alias_model(function_name, alias, version, routing))

    def list_versions(self, function_name: str) -> list[str]:
        """Return published Version numbers, ascending, without ``$LATEST``."""
        found = [
            int(v.Version)
            for v in self._fns.versions(function_name)
            if v.Version and v.Version != "$LATEST"
        ]
        return [str(n) for n in sorted(found)]

    def function_exists(self, function_name: str) -> bool:
        """Say whether a Function exists."""
        from botocore.exceptions import ClientError  # noqa: PLC0415

        try:
            return self._fns.get(function_name) is not None
        except ClientError as err:
            if err.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
                return False
            raise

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
            The fields Release sets.  ``image_uri`` is always ``None``: botocraft
            reads only ``GetFunctionConfiguration``, which does not return it.

        Raises:
            LookupError: If the Function does not exist.

        """
        fn = self._fn(function_name)
        image = fn.ImageConfigResponse
        command = image.ImageConfig.Command if image and image.ImageConfig else None
        storage = fn.EphemeralStorage
        variables = fn.Environment.Variables if fn.Environment else None
        return LiveConfiguration(
            version=str(fn.Version),
            image_uri=None,
            command=list(command or []),
            memory=int(fn.MemorySize or 0),
            timeout=int(fn.Timeout or 0),
            ephemeral_storage=int(storage.Size) if storage and storage.Size else 512,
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


class StateGateway(Protocol):
    """What the Lookups need from S3."""

    def read(
        self, bucket: str, key: str, profile: str | None, region: str | None
    ) -> bytes:
        """Return the bytes of one S3 object."""


class BotocraftStateGateway:
    """``StateGateway`` over botocraft's ``S3Object``."""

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
            ConfigurationError: If S3 refuses or cannot find the object.

        """
        import boto3  # noqa: PLC0415
        from botocore.exceptions import BotoCoreError, ClientError  # noqa: PLC0415
        from botocraft.services.s3 import S3Object  # noqa: PLC0415

        from lambwright.exc import ConfigurationError  # noqa: PLC0415

        session = boto3.Session(profile_name=profile, region_name=region)
        obj = S3Object(BucketName=bucket, Key=key)
        obj.set_session(session)
        try:
            body = obj.contents().Body
            return body.read() if body is not None else b""
        except (ClientError, BotoCoreError) as err:
            msg = f"cannot read s3://{bucket}/{key}: {err}"
            raise ConfigurationError(msg) from err
