"""Refuse ``${...}`` placeholders in values needed before the state is read."""

from __future__ import annotations

from typing import TYPE_CHECKING

from lambwright.models.placeholders import PLACEHOLDER

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from lambwright.models.config import Config

#: Why a placeholder is refused; shared by every message.
LITERAL_REASON = "this value is needed before the Terraform state can be read"

#: One checked value: its path and the check that refuses a bad placeholder.
_Check = tuple[str, str, "Callable[[str], str | None]"]


def namespaces(text: str) -> list[str]:
    """
    Return the first dotted segment of every placeholder in ``text``.

    Args:
        text: The string to inspect.

    Returns:
        Namespaces such as ``terraform`` or ``lambwright``, in order.

    """
    return [m.group(1).split(".")[0] for m in PLACEHOLDER.finditer(text)]


def _no_terraform(text: str) -> str | None:
    """
    Name the first ``terraform`` placeholder namespace in ``text``.

    Args:
        text: The string to inspect.

    Returns:
        ``"terraform"`` if present, otherwise ``None``.

    """
    return "terraform" if "terraform" in namespaces(text) else None


def _only_lambwright(text: str) -> str | None:
    """
    Name the first placeholder namespace in ``text`` other than ``lambwright``.

    Args:
        text: The string to inspect.

    Returns:
        The offending namespace, otherwise ``None``.

    """
    return next((n for n in namespaces(text) if n != "lambwright"), None)


class LiteralPlaceholderGuard:
    """
    Check a :class:`Config` for placeholders where a literal is required.

    Messages name the field path and the placeholder namespace, never the text
    around the placeholder.

    Args:
        config: The parsed configuration to check.

    """

    def __init__(self, config: Config) -> None:
        """
        Hold the configuration to check.

        Args:
            config: The parsed configuration to check.

        """
        #: The configuration under check.
        self.config = config

    def check(self) -> None:
        """
        Refuse every placeholder that is not allowed where it appears.

        Raises:
            ValueError: Naming the first offending field.

        """
        for path, text, refuse in self._values():
            namespace = refuse(text)
            if namespace:
                msg = (
                    f"{path} must not use ${{{namespace}.*}} placeholders: "
                    f"{LITERAL_REASON}"
                )
                raise ValueError(msg)
        for path, keys in self._mappings():
            if any(PLACEHOLDER.search(key) for key in keys):
                msg = (
                    f"a key in {path} must not contain a placeholder: {LITERAL_REASON}"
                )
                raise ValueError(msg)

    def _values(self) -> Iterator[_Check]:
        """
        Yield every value that has a restriction.

        Yields:
            ``(path, text, refuse)`` triples.

        """
        cfg = self.config
        yield "project", cfg.project, _no_terraform
        if cfg.terraform:
            tf = cfg.terraform
            yield "terraform.statefile", tf.statefile, _only_lambwright
            for name in ("profile", "region"):
                if (value := getattr(tf, name)) is not None:
                    yield f"terraform.{name}", value, _no_terraform
        for env, spec in cfg.environments.items():
            yield f"environments.{env}.profile", spec.profile, _no_terraform
            yield f"environments.{env}.region", spec.region, _no_terraform
            yield from self._env_files(f"environments.{env}", spec.env_files)
        for fn, fn_cfg in cfg.functions.items():
            yield from self._env_files(f"functions.{fn}", fn_cfg.env_files)

    @staticmethod
    def _env_files(prefix: str, files: list[str]) -> Iterator[_Check]:
        """
        Yield each env file path with the ``lambwright``-only restriction.

        Args:
            prefix: The owning field path.
            files: The ``env_files`` list.

        Yields:
            ``(path, text, refuse)`` triples.

        """
        for i, text in enumerate(files):
            yield f"{prefix}.env_files[{i}]", text, _only_lambwright

    def _mappings(self) -> Iterator[tuple[str, Mapping[str, object]]]:
        """
        Yield every mapping whose keys must be literal.

        Yields:
            ``(path, mapping)`` pairs.

        """
        cfg = self.config
        yield "environments", cfg.environments
        yield "functions", cfg.functions
        yield "secrets", cfg.secrets.entries
        if cfg.terraform:
            yield "terraform.lookups", cfg.terraform.lookups
        for fn, fn_cfg in cfg.functions.items():
            if isinstance(fn_cfg.environment, dict):
                yield f"functions.{fn}.environment", fn_cfg.environment
            yield f"functions.{fn}.secrets", fn_cfg.secrets.entries
            yield (
                f"functions.{fn}.per_environment_overrides",
                fn_cfg.per_environment_overrides,
            )
            for env, override in fn_cfg.per_environment_overrides.items():
                if isinstance(override.environment, dict) and override.environment:
                    yield (
                        f"functions.{fn}.per_environment_overrides.{env}.environment",
                        override.environment,
                    )
