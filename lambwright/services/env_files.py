"""Layered Env files."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from lambwright.exc import ConfigurationError
from lambwright.services.config_loader import _replace

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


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
                missing or unreadable.

        """
        values: dict[str, str] = {}
        origin: dict[str, str] = {}
        for raw in paths:
            path = self._resolve(raw, replacements)
            try:
                text = path.read_text()
            except OSError as exc:
                msg = f"cannot read Env file {path}: {exc.strerror or 'error'}"
                raise ConfigurationError(msg) from exc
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
            filled = _replace(raw, dict(replacements))
        except ConfigurationError as exc:
            msg = f"Env file path {raw!r}: {exc}"
            raise ConfigurationError(msg) from exc
        path = Path(filled)
        return path if path.is_absolute() else self.base_dir / path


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
