"""Create, update, compare and delete Secrets in Parameter Store."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from lambwright.exc import ConfigurationError, LambwrightError, SecretWriteError

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from lambwright.models.config import SecretSpec
    from lambwright.services.env_files import EnvValues
    from lambwright.services.gateway import ParameterGateway


@dataclass(frozen=True)
class SecretChange:
    """What applying one Secret would do; never holds a value."""

    #: ``project`` or ``function``.
    scope: str
    #: The Function the Secret belongs to; ``None`` for a project-scope Secret.
    function: str | None
    #: The Secret name.
    name: str
    #: The Parameter Store path.
    path: str
    #: ``new`` if absent, ``changed`` if the value differs, ``same`` otherwise.
    status: Literal["new", "changed", "same"]


@dataclass(frozen=True)
class StoredSecret:
    """Where one Secret is stored and its current version; never its value."""

    #: ``project`` or ``function``.
    scope: str
    #: The Secret name.
    name: str
    #: The Parameter Store path.
    path: str
    #: The Parameter's current version; ``None`` if it does not exist.
    version: int | None


class SecretService:
    """
    Write the Secrets a configuration declares.

    Values are compared only inside this service; messages and results carry
    names, paths and statuses, never a value.

    Args:
        gateway: The Parameter Store calls.
        progress: Called with one line per step.

    """

    def __init__(
        self,
        gateway: ParameterGateway,
        progress: Callable[[str], None] = lambda _: None,
    ) -> None:
        """
        Store the collaborators.

        Args:
            gateway: The Parameter Store calls.
            progress: Called with one line per step.

        """
        #: The Parameter Store calls.
        self._gw = gateway
        #: Called with one line per step; never with a value.
        self._progress = progress

    @staticmethod
    def _unique(secrets: Sequence[SecretSpec]) -> list[SecretSpec]:
        """
        Drop repeats of a path.

        Args:
            secrets: Secrets for every Function.

        Returns:
            The Secrets in order, each path once.

        Raises:
            ConfigurationError: If one path is declared with a different KMS key
                or environment key.

        """
        seen: dict[str, SecretSpec] = {}
        for item in secrets:
            first = seen.setdefault(item.path, item)
            if (first.kms_key_arn, first.env_key) != (item.kms_key_arn, item.env_key):
                msg = (
                    f"Secret {item.path} is declared with different "
                    "KMS keys or environment keys"
                )
                raise ConfigurationError(msg)
        return list(seen.values())

    @staticmethod
    def _value(item: SecretSpec, env: EnvValues | Mapping[str, EnvValues]) -> str:
        """
        Find the value that supplies one Secret.

        Args:
            item: The Secret.
            env: The Env values for every Secret, or keyed by Secret path.

        Returns:
            The value.

        Raises:
            ConfigurationError: If there are no Env values for the Secret's path
                or its environment key has no value; names the key, never a value.

        """
        values = env.get(item.path) if isinstance(env, Mapping) else env
        if values is None or item.env_key not in values.values:
            msg = f"Secret {item.path}: no value for env key {item.env_key}"
            raise ConfigurationError(msg)
        return values.values[item.env_key]

    def _plan(
        self, secrets: Sequence[SecretSpec], env: EnvValues | Mapping[str, EnvValues]
    ) -> list[tuple[SecretSpec, SecretChange]]:
        """
        Compare each Secret with Parameter Store.

        Args:
            secrets: Secrets for every Function.
            env: The Env values for every Secret, or keyed by Secret path.

        Returns:
            ``(spec, change)`` per unique path.

        Raises:
            ConfigurationError: If an environment key has no value.

        """
        items = self._unique(secrets)
        for item in items:
            self._value(item, env)
        plan = []
        for item in items:
            stored = self._gw.get(item.path)
            if stored is None:
                status: Literal["new", "changed", "same"] = "new"
            elif stored.value == self._value(item, env):
                status = "same"
            else:
                status = "changed"
            change = SecretChange(item.scope, None, item.name, item.path, status)
            plan.append((item, change))
        return plan

    def diff(
        self, secrets: Sequence[SecretSpec], env: EnvValues | Mapping[str, EnvValues]
    ) -> list[SecretChange]:
        """
        Compare the Secrets with Parameter Store; writes nothing.

        Args:
            secrets: Secrets for every Function.
            env: The Env values for every Secret, or keyed by Secret path.

        Returns:
            One change per unique path.

        Raises:
            ConfigurationError: If an environment key has no value.

        """
        return [change for _, change in self._plan(secrets, env)]

    def create(
        self, secrets: Sequence[SecretSpec], env: EnvValues | Mapping[str, EnvValues]
    ) -> list[SecretChange]:
        """
        Write Secrets that do not exist yet.

        Args:
            secrets: Secrets for every Function.
            env: The Env values for every Secret, or keyed by Secret path.

        Returns:
            One change per unique path; ``same`` ones are not written.

        Raises:
            ConfigurationError: If a value is missing or a target already exists
                with a different value; nothing is written.
            SecretWriteError: If a write fails part-way.

        """
        plan = self._plan(secrets, env)
        clash = [c.path for _, c in plan if c.status == "changed"]
        if clash:
            msg = f"cannot create; already exist: {', '.join(clash)}"
            raise ConfigurationError(msg)
        return self._apply(plan, env)

    def update(
        self, secrets: Sequence[SecretSpec], env: EnvValues | Mapping[str, EnvValues]
    ) -> list[SecretChange]:
        """
        Overwrite Secrets whose value changed.

        Args:
            secrets: Secrets for every Function.
            env: The Env values for every Secret, or keyed by Secret path.

        Returns:
            One change per unique path; ``same`` ones are not written.

        Raises:
            ConfigurationError: If a value is missing or a target does not exist;
                nothing is written.
            SecretWriteError: If a write fails part-way.

        """
        plan = self._plan(secrets, env)
        missing = [c.path for _, c in plan if c.status == "new"]
        if missing:
            msg = f"cannot update; do not exist: {', '.join(missing)}"
            raise ConfigurationError(msg)
        return self._apply(plan, env)

    def _apply(
        self,
        plan: list[tuple[SecretSpec, SecretChange]],
        env: EnvValues | Mapping[str, EnvValues],
    ) -> list[SecretChange]:
        """
        Write every Secret that is not ``same``.

        Args:
            plan: The validated plan.
            env: The Env values for every Secret, or keyed by Secret path.

        Returns:
            The changes.

        Raises:
            SecretWriteError: If a write fails; lists the paths already written
                and the one that failed.

        """
        written: list[str] = []
        for item, change in plan:
            if change.status == "same":
                self._progress(f"{change.path}: unchanged")
                continue
            try:
                self._gw.put(item.path, self._value(item, env), item.kms_key_arn)
            except LambwrightError as exc:
                done = ", ".join(written) or "none"
                msg = (
                    f"stopped writing Secrets; written: {done}; "
                    f"failed on {change.path}: {exc}"
                )
                raise SecretWriteError(msg) from None
            written.append(change.path)
            self._progress(f"{change.path}: {change.status}")
        return [change for _, change in plan]

    def show(self, secrets: Sequence[SecretSpec]) -> list[StoredSecret]:
        """
        Read each Secret's current version; the value read is dropped at once.

        Args:
            secrets: Secrets for every Function.

        Returns:
            One entry per unique path.

        """
        found = []
        for item in self._unique(secrets):
            stored = self._gw.get(item.path)
            version = stored.version if stored is not None else None
            found.append(StoredSecret(item.scope, item.name, item.path, version))
        return found

    def delete(self, secrets: Sequence[SecretSpec]) -> list[str]:
        """
        Delete the Secrets' Parameters; a missing one is skipped.

        Args:
            secrets: Secrets for every Function.

        Returns:
            The paths deleted, each once.

        """
        deleted = []
        for item in self._unique(secrets):
            if self._gw.get(item.path) is None:
                self._progress(f"{item.path}: not found, skipped")
                continue
            self._gw.delete(item.path)
            deleted.append(item.path)
            self._progress(f"{item.path}: deleted")
        return deleted
