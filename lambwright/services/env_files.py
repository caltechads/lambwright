"""Layered Env files."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from lambwright.exc import ConfigurationError
from lambwright.services.placeholders import replace_text
from lambwright.services.replacements import ReplacementValues

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from lambwright.models.config import Config, SecretSpec


#: A ``${env.NAME}`` reference; group 1 is ``NAME``.
_ENV_REFERENCE = re.compile(r"\$\{env\.([A-Za-z_][A-Za-z0-9_]*)\}")


def consumed_keys(config: Config) -> frozenset[str]:
    """
    Name the Env keys the file uses: every ``${env.NAME}`` anywhere in it.

    That covers the Image, every Function's settings and per-Environment
    overrides, and every Secret's value (always one ``${env.NAME}``).  Keys an
    Env file defines but the file never references are not consumed.

    Args:
        config: The loaded file.

    Returns:
        The ``NAME`` of every ``${env.NAME}``.

    """
    return frozenset(_ENV_REFERENCE.findall(config.model_dump_json()))


def mask_values(text: str, values: Iterable[str]) -> str:
    """
    Replace every value, and its ``repr()``- and JSON-escaped forms, with ``***``.

    Like ``LookupValues.redact``: an empty value is skipped, so it never masks
    every position of the text, and the longest form is replaced first, so a
    value that contains a shorter one is masked whole.

    Args:
        text: Any text.
        values: The values to mask.

    Returns:
        The text with every value masked.

    """
    forms = {
        form
        for value in values
        if value
        for form in (
            value,
            repr(value)[1:-1],
            json.dumps(value)[1:-1],
            json.dumps(value, ensure_ascii=False)[1:-1],
        )
    }
    for form in sorted(forms, key=len, reverse=True):
        text = text.replace(form, "***")
    return text


class EnvSource(Protocol):
    """Gives the Env values a Function sees."""

    def for_function(self, name: str | None) -> EnvValues:
        """
        Return the Env values of one Function.

        Args:
            name: The Function's key in ``functions:``; ``None`` for the
                Environment's files alone.

        """
        ...


@dataclass(frozen=True)
class EnvValues:
    """
    The merged values of a list of Env files.

    Args:
        values: Key to value; later files override earlier ones.
        origin: Key to the path of the file whose value won (never the value).

    """

    #: Key to value.  Hidden from ``repr`` so a value never reaches a log.
    values: dict[str, str] = field(repr=False)
    #: Key to the path of the winning file.
    origin: dict[str, str]

    def for_function(self, name: str | None) -> EnvValues:  # noqa: ARG002
        """
        Return these values for any Function, so one set can stand for all.

        Args:
            name: Ignored.

        Returns:
            This object.

        """
        return self

    def redact(self, text: str) -> str:
        """
        Mask every value, also in its ``repr()``- and JSON-escaped forms.

        Args:
            text: Any text that may contain a value.

        Returns:
            The text with every non-empty value replaced by ``***``.

        """
        return mask_values(text, self.values.values())


class EnvFileLayers:
    """
    Read Env files in order and merge them, later files winning.

    Args:
        base_dir: The directory relative paths resolve against (the directory
            of ``lambwright.yml``).

    """

    def __init__(self, base_dir: Path) -> None:
        """
        Remember the directory relative paths resolve against.

        Args:
            base_dir: The directory of ``lambwright.yml``.

        """
        #: The directory relative paths resolve against.
        self.base_dir = base_dir

    def load(self, paths: Sequence[str], replacements: Mapping[str, str]) -> EnvValues:
        """
        Read and merge the files.

        Args:
            paths: Env file paths; may hold ``${lambwright.*}``, ``${environment}``
                and ``${version}``.
            replacements: Placeholder values, from
                :meth:`ReplacementValues.values`.

        Returns:
            The merged values and the file each key came from.

        Raises:
            ConfigurationError: If a path holds a placeholder with no value
                (such as ``${env.X}`` or ``${terraform.X}``) or a file is
                missing, unreadable or not UTF-8; the message names the file
                and none of its contents.

        """
        values: dict[str, str] = {}
        origin: dict[str, str] = {}
        for raw in paths:
            path = self._resolve(raw, replacements)
            try:
                text = path.read_text(encoding="utf-8")
            except OSError as exc:
                msg = f"cannot read Env file {path}: {exc.strerror or 'error'}"
                raise ConfigurationError(msg) from exc
            except UnicodeDecodeError:
                # The decode error quotes a byte of the file and its offset,
                # which may be part of a Secret: name the file only.
                msg = f"cannot read Env file {path}: it is not UTF-8"
                raise ConfigurationError(msg) from None
            for key, value in _parse(text).items():
                values[key] = value
                origin[key] = str(path)
        return EnvValues(values=values, origin=origin)

    def _resolve(self, raw: str, replacements: Mapping[str, str]) -> Path:
        """
        Fill placeholders in a path and anchor it to ``base_dir``.

        Args:
            raw: The path as written.
            replacements: Placeholder values.

        Returns:
            The absolute path.

        Raises:
            ConfigurationError: If a placeholder cannot be filled.

        """
        try:
            filled = replace_text(raw, dict(replacements))
        except ConfigurationError as exc:
            msg = f"Env file path {raw!r}: {exc}"
            raise ConfigurationError(msg) from exc
        path = Path(filled)
        return path if path.is_absolute() else self.base_dir / path


class FunctionEnvValues:
    """
    The Env values each Function sees in one Environment.

    A Function's files are the Environment's ``env_files`` followed by its own
    ``env_files``; a later file wins.  Each Function's files are read once, on
    first use, and kept so :meth:`redact` can mask the values the file uses.

    Args:
        config: The loaded file.
        environment: The Environment name, a key of ``config.environments``.
        version: The project version, for ``${version}`` in a path.
        base_dir: The directory of ``lambwright.yml``.

    """

    def __init__(
        self, config: Config, environment: str, version: str, base_dir: Path
    ) -> None:
        """
        Hold the collaborators; read nothing yet.

        Args:
            config: The loaded file.
            environment: The Environment name.
            version: The project version.
            base_dir: The directory of ``lambwright.yml``.

        """
        #: The loaded file.
        self._config = config
        #: The Environment name.
        self._environment = environment
        #: Values for placeholders in the paths.
        self._replacements = ReplacementValues(config.project, environment, version)
        #: Reads and merges the files.
        self._files = EnvFileLayers(base_dir)
        #: What each Function (``None``: the Environment alone) has read so far.
        self._loaded: dict[str | None, EnvValues] = {}
        #: The Env keys the file references; only their values are masked.
        self._consumed = consumed_keys(config)

    def for_function(self, name: str | None) -> EnvValues:
        """
        Read, once, the files of one Function.

        Args:
            name: The Function's key in ``functions:``; ``None`` for the
                Environment's files alone.

        Returns:
            The merged values, the Function's files winning.

        Raises:
            ConfigurationError: If a file is missing or its path cannot be filled.

        """
        if name not in self._loaded:
            paths = list(self._config.environments[self._environment].env_files)
            if name is not None:
                paths += self._config.functions[name].env_files
            self._loaded[name] = self._files.load(
                paths, self._replacements.values(name)
            )
        return self._loaded[name]

    def paths(self, name: str | None) -> list[Path]:
        """
        Resolve the files of one Function without reading them.

        Args:
            name: The Function's key in ``functions:``; ``None`` for the
                Environment's files alone.

        Returns:
            The absolute paths, in layer order.

        Raises:
            ConfigurationError: If a path cannot be filled.

        """
        raw = list(self._config.environments[self._environment].env_files)
        if name is not None:
            raw += self._config.functions[name].env_files
        replacements = self._replacements.values(name)
        return [self._files._resolve(item, replacements) for item in raw]  # noqa: SLF001

    def for_secrets(
        self, secrets: Mapping[str, Sequence[SecretSpec]]
    ) -> dict[str, EnvValues]:
        """
        Pick the Env values that supply each Secret.

        A project Secret has one Parameter for every Function, so its value
        comes from the Environment's files alone; a Function Secret's comes
        from that Function's layered files.

        Args:
            secrets: Each Function's Secrets, keyed by Function name.

        Returns:
            Env values keyed by Secret path.

        Raises:
            ConfigurationError: If a file is missing or its path cannot be filled.

        """
        found: dict[str, EnvValues] = {}
        for name, specs in secrets.items():
            for spec in specs:
                source = None if spec.scope == "project" else name
                found[spec.path] = self.for_function(source)
        return found

    def redact(self, text: str) -> str:
        """
        Mask the values of every consumed key read so far, by any Function.

        Only keys the file references (``${env.NAME}`` in the Image, a
        Function, or a Secret) are masked, so an unrelated ``DEBUG=1`` never
        turns every ``1`` in the output into ``***``.  A consumed value is
        masked however short it is, because it may be a Secret; a very short
        one can therefore mask unrelated text too.  An empty value is skipped.

        Args:
            text: Any text that may contain a value.

        Returns:
            The text with every consumed, non-empty value replaced by ``***``.

        """
        return mask_values(
            text,
            (
                value
                for env in self._loaded.values()
                for key, value in env.values.items()
                if key in self._consumed
            ),
        )


def _parse(text: str) -> dict[str, str]:
    """
    Read ``KEY=value`` lines.

    Args:
        text: The file contents.

    Returns:
        Its values.  Blank lines, ``#`` comments and lines without ``=`` are
        skipped; the first ``=`` splits; key and value are trimmed.

    """
    found: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            found[key.strip()] = value.strip()
    return found
