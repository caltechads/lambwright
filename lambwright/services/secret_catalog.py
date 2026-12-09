"""Which Secrets the selected Functions have, and which Functions get each."""

from __future__ import annotations

from typing import TYPE_CHECKING

from lambwright.exc import ConfigurationError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from lambwright.models.config import Config, FunctionSpec, SecretSpec


class SecretCatalog:
    """
    The Secrets of the selected Functions, keyed by Function.

    ``SecretChange`` and ``StoredSecret`` carry no Function, because a project
    Secret belongs to every Function; this catalog answers which Functions get
    each path, so output can be labelled with them.

    Args:
        config: The loaded file.
        specs: The resolved Functions selected for the command.

    Raises:
        ConfigurationError: If the file declares no Secrets anywhere.

    """

    def __init__(self, config: Config, specs: Sequence[FunctionSpec]) -> None:
        """
        Refuse a file without Secrets, then index the selected Functions.

        Args:
            config: The loaded file.
            specs: The resolved Functions selected for the command.

        Raises:
            ConfigurationError: If neither the project nor any Function declares
                a Secret.

        """
        declared = config.secrets.entries or any(
            fn.secrets.entries for fn in config.functions.values()
        )
        if not declared:
            msg = (
                "no secrets defined: add a secrets: section to lambwright.yml "
                "or to a function"
            )
            raise ConfigurationError(msg)
        #: Each selected Function's Secrets, keyed by Function name, in file order.
        self.by_function: dict[str, list[SecretSpec]] = {
            spec.name: list(spec.secrets) for spec in specs
        }

    def secrets(self) -> list[SecretSpec]:
        """
        List every selected Function's Secrets.

        Returns:
            The Secrets in file order; a project Secret appears once per Function.

        """
        return [s for specs in self.by_function.values() for s in specs]

    def functions(self, path: str) -> list[str]:
        """
        Name the selected Functions that get a Secret.

        Args:
            path: The Secret's Parameter Store path.

        Returns:
            Function names in file order.

        """
        return [
            name
            for name, specs in self.by_function.items()
            if any(s.path == path for s in specs)
        ]
