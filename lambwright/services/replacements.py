"""Values for ``${lambwright.*}`` replacements."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ReplacementValues:
    """
    The built-in replacement values for one Environment.

    Args:
        project: The project name.
        environment: The Environment name.
        version: The project version.

    """

    #: The project name.
    project: str
    #: The Environment name.
    environment: str
    #: The project version.
    version: str

    def values(self, function: str | None = None) -> dict[str, str]:
        """
        Return replacements keyed by placeholder name.

        Args:
            function: The Function in scope, if any.

        Returns:
            ``lambwright.*`` names plus the bare ``environment`` and ``version``
            aliases; ``lambwright.function`` only when ``function`` is given.

        """
        found = {
            "lambwright.project": self.project,
            "lambwright.environment": self.environment,
            "lambwright.version": self.version,
            "environment": self.environment,
            "version": self.version,
        }
        if function is not None:
            found["lambwright.function"] = function
        return found
