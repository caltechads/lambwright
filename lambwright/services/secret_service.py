"""Create, update, compare and delete Secrets in Parameter Store."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from lambwright.exc import ConfigurationError, LambwrightError, SecretWriteError

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from lambwright.models.config import SecretSpec
    from lambwright.services.env_files import EnvValues
    from lambwright.services.gateway import ParameterGateway

#: A pinned ``ssm:<path>:<version>`` environment value.
_PINNED = re.compile(r"^ssm:(?P<path>/[^:]+):(?P<version>\d+)$")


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
        #: Every value :meth:`sync` has read, so the caller can mask them.
        self._values: list[str] = []

    @property
    def read_values(self) -> tuple[str, ...]:
        """
        The values :meth:`sync` has read so far.

        Returns:
            Secret values; never print them, only pass them to a mask.

        """
        return tuple(self._values)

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

    def _read_pinned(self, environment_values: Mapping[str, str]) -> dict[str, str]:
        """
        Read the exact Parameter version behind each pinned ``ssm:`` value.

        Args:
            environment_values: A Function's live environment.

        Returns:
            Variable name to value, for the pinned ``ssm:`` ones only.

        Raises:
            ConfigurationError: If a version does not exist, or a value holds a
                line break; names the Parameter and version or the key only.

        """
        found: dict[str, str] = {}
        for key, raw in environment_values.items():
            match = _PINNED.match(raw)
            if match is None:
                continue
            path, version = match["path"], int(match["version"])
            stored = self._gw.get_version(path, version)
            if stored is None:
                msg = f"parameter {path} version {version} does not exist"
                raise ConfigurationError(msg)
            self._values.append(stored.value)
            if any(ch in stored.value for ch in "\r\n\0"):
                msg = f"{key}: value holds a line break or NUL; cannot write it"
                raise ConfigurationError(msg)
            found[key] = stored.value
        return found

    def sync(self, environment_values: Mapping[str, str], output: Path) -> list[str]:
        """
        Write the pinned Secrets of a live environment to a local file.

        Only ``ssm:<path>:<n>`` values are written, as ``NAME=value`` lines
        (``NAME`` is the environment variable); other variables are skipped.
        A value with a line break is refused, since it would corrupt the file.
        Everything is read before the file system is touched.  An existing
        ``output`` is renamed to ``<output>.bak`` (replacing an older one)
        and made 0600, unless it is a symbolic link, whose target is left
        alone; the new file is created with mode 0600 from the start.

        Args:
            environment_values: A Function's live environment variables.
            output: The file to write.

        Returns:
            The names written, sorted.

        Raises:
            ConfigurationError: If ``output`` is a directory, a version does not
                exist, or a value holds a line break.

        """
        if output.is_dir():
            msg = f"output {output} is a directory"
            raise ConfigurationError(msg)
        found = self._read_pinned(environment_values)
        names = sorted(found)
        if output.exists() or output.is_symlink():
            backup = output.with_name(output.name + ".bak")
            output.replace(backup)
            if not backup.is_symlink():  # chmod would change the link's target
                backup.chmod(0o600)
        fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.writelines(f"{name}={found[name]}\n" for name in names)
        return names
