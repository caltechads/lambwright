"""The Secrets each Function declares: paths, KMS keys and name clashes."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from lambwright.exc import ConfigurationError
from lambwright.models.config import SecretSpec
from lambwright.services.config_loader import _replace
from lambwright.services.replacements import ReplacementValues

if TYPE_CHECKING:
    from lambwright.models.config import Config, SecretsBlock
    from lambwright.services.lookups import LookupReader


class SecretDeclarations:
    """
    Work out the Secrets of each Function for one Environment.

    A Secret's value is never read here; only the key of the local env source
    that will supply it (``env_key``) is carried.

    Args:
        config: The loaded file.
        environment: The Environment name.
        version: The project version.
        lookups: Answers ``${terraform.X}`` in KMS key ARNs.

    Raises:
        ConfigurationError: If a ``secrets:`` section is unusable; see
            :meth:`for_function`.

    """

    def __init__(
        self, config: Config, environment: str, version: str, lookups: LookupReader
    ) -> None:
        """
        Check every ``secrets:`` section, then hold the collaborators.

        Args:
            config: The loaded file.
            environment: The Environment name.
            lookups: Answers ``${terraform.X}`` in KMS key ARNs.

        """
        #: The loaded file.
        self._config = config
        #: The Environment name.
        self._environment = environment
        #: The built-in replacement values.
        self._replacements = ReplacementValues(config.project, environment, version)
        #: Answers ``${terraform.X}`` in KMS key ARNs.
        self._lookups = lookups
        self._check_sections()

    def _check_sections(self) -> None:
        """
        Check each ``secrets:`` section against the rules for its scope.

        Raises:
            ConfigurationError: If a section declares no secrets, the project
                section has no ``default_kms_key_arn``, or a Function section
                has neither its own default nor the project's.

        """
        project = self._config.secrets
        self._check_has_secrets("secrets", project)
        if project.entries and project.default_kms_key_arn is None:
            msg = "secrets: has no default_kms_key_arn"
            raise ConfigurationError(msg)
        for name, fn in self._config.functions.items():
            where = f"functions.{name}.secrets"
            self._check_has_secrets(where, fn.secrets)
            if (
                fn.secrets.entries
                and fn.secrets.default_kms_key_arn is None
                and project.default_kms_key_arn is None
            ):
                msg = (
                    f"{where} has no default_kms_key_arn and the project "
                    "secrets: section has none"
                )
                raise ConfigurationError(msg)

    @staticmethod
    def _check_has_secrets(where: str, block: SecretsBlock) -> None:
        """
        Reject a section that sets a key but declares no secrets.

        Args:
            where: The section's name, for the message.
            block: The section.

        Raises:
            ConfigurationError: If ``default_kms_key_arn`` is set with no secrets.

        """
        if not block.entries and block.default_kms_key_arn is not None:
            msg = f"{where} declares no secrets"
            raise ConfigurationError(msg)

    def for_function(self, name: str) -> list[SecretSpec]:
        """
        Return the Secrets that apply to one Function.

        Project Secrets come first; a Function Secret of the same name replaces
        the project one.

        Args:
            name: The Function's key in ``functions:``.

        Returns:
            The Secrets, each with its path and KMS key resolved.

        Raises:
            ConfigurationError: If the Function's ``environment:`` declares a
                variable named like one of these Secrets.

        """
        fn = self._config.functions[name]
        found: dict[str, SecretSpec] = {}
        scopes: list[tuple[Literal["project", "function"], SecretsBlock, str | None]]
        scopes = [
            ("project", self._config.secrets, None),
            ("function", fn.secrets, name),
        ]
        for scope, block, function in scopes:
            for key, entry in block.entries.items():
                found[key] = SecretSpec(
                    name=key,
                    scope=scope,
                    path=self._path(key, function),
                    kms_key_arn=self._key_arn(name, block, entry.kms_key_arn),
                    env_key=entry.value[len("${env.") : -1],
                )
        self._check_clash(name, found)
        return list(found.values())

    def _path(self, key: str, function: str | None) -> str:
        """
        Build a Secret's Secrets Manager path.

        Args:
            key: The Secret's name.
            function: The Function for a Function Secret, else ``None``.

        Returns:
            ``/<project>/<environment>/[<function>/]<key>``.

        """
        parts = [self._config.project, self._environment]
        if function is not None:
            parts.append(function)
        return "/" + "/".join([*parts, key])

    def _key_arn(self, function: str, block: SecretsBlock, own: str | None) -> str:
        """
        Pick and fill the KMS key ARN: the Secret's, the section's, the project's.

        Args:
            function: The Function being resolved; fills ``${lambwright.function}``.
            block: The section the Secret is in.
            own: The Secret's own ``kms_key_arn``, if any.

        Returns:
            The ARN with ``${terraform.X}`` and ``${lambwright.*}`` replaced.

        """
        project = self._config.secrets
        arn = own or block.default_kms_key_arn or project.default_kms_key_arn
        assert arn is not None  # noqa: S101  (checked in __init__)
        return _replace(arn, self._replacements.values(function), self._lookups)

    def _check_clash(self, name: str, found: dict[str, SecretSpec]) -> None:
        """
        Reject an ``environment:`` variable named like a Secret.

        Args:
            name: The Function.
            found: Its Secrets by name.

        Raises:
            ConfigurationError: On a clash; names the variable, never a value.

        """
        fn = self._config.functions[name]
        override = fn.per_environment_overrides.get(self._environment)
        environment = (
            override.environment
            if override is not None and override.environment is not None
            else fn.environment
        )
        clash = sorted(set(environment) & set(found))
        if clash:
            msg = (
                f"function {name!r}: environment variable(s) {', '.join(clash)} "
                "are also declared as secrets"
            )
            raise ConfigurationError(msg)
