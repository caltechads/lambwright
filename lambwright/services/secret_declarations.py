"""The Secrets each Function declares: paths, KMS keys and name clashes."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from lambwright.exc import ConfigurationError
from lambwright.models.config import SecretSpec
from lambwright.services.placeholders import replace_text
from lambwright.services.replacements import ReplacementValues

if TYPE_CHECKING:
    from collections.abc import Mapping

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
            version: The project version, for ``${version}`` in a KMS key ARN.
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

    def for_function(
        self, name: str, environment: Mapping[str, str]
    ) -> list[SecretSpec]:
        """
        Return the Secrets that apply to one Function.

        Project Secrets come first; a Function Secret of the same name replaces
        the project one.

        Args:
            name: The Function's key in ``functions:``.
            environment: The Function's resolved, merged ``environment`` map
                for this Environment, before the Secrets are injected.

        Returns:
            The Secrets, each with its path and KMS key resolved.

        Raises:
            ConfigurationError: If ``environment`` has a variable named like
                one of these Secrets: a Secret never overwrites a variable.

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
                    kms_key_arn=self._key_arn(key, function, block, entry.kms_key_arn),
                    env_key=entry.value[len("${env.") : -1],
                )
        self._check_clash(name, found, environment)
        return list(found.values())

    def _path(self, key: str, function: str | None) -> str:
        """
        Build a Secret's Parameter Store path.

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

    def _key_arn(
        self, key: str, function: str | None, block: SecretsBlock, own: str | None
    ) -> str:
        """
        Pick and fill the KMS key ARN: the Secret's, the section's, the project's.

        ``${lambwright.function}`` is replaced only when the key comes from
        Function scope; the project's key (its Secrets or its default, even
        inherited by a Function section) is one key for every Function.

        Args:
            key: The Secret's name, for the message.
            function: The Function for a Function-scope Secret, else ``None``.
            block: The section the Secret is in.
            own: The Secret's own ``kms_key_arn``, if any.

        Returns:
            The ARN with ``${terraform.X}`` and ``${lambwright.*}`` replaced.

        Raises:
            ConfigurationError: If the ARN cannot be filled; names the Secret.

        """
        arn = own or block.default_kms_key_arn
        if arn is None:
            arn = self._config.secrets.default_kms_key_arn
            function = None
        assert arn is not None  # noqa: S101  (checked in __init__)
        try:
            return replace_text(arn, self._replacements.values(function), self._lookups)
        except ConfigurationError as exc:
            msg = f"kms key of secret {key!r}: {exc}"
            raise ConfigurationError(msg) from None

    @staticmethod
    def _check_clash(
        name: str, found: Mapping[str, SecretSpec], environment: Mapping[str, str]
    ) -> None:
        """
        Reject a resolved ``environment`` variable named like a Secret.

        Args:
            name: The Function.
            found: Its Secrets by name.
            environment: Its resolved, merged ``environment`` map.

        Raises:
            ConfigurationError: On a clash; names the variable, never a value.

        """
        clash = sorted(set(environment) & set(found))
        if clash:
            msg = (
                f"function {name!r}: environment variable(s) {', '.join(clash)} "
                "are also declared as secrets"
            )
            raise ConfigurationError(msg)
