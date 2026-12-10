"""Check ``lambwright.yml`` for one Environment without changing anything."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from pydantic import ValidationError

from lambwright.exc import ConfigurationError
from lambwright.services.config_loader import resolve
from lambwright.services.function_names import (
    check_function_name,
    check_project_name,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from lambwright.models.config import Config, FunctionSpec
    from lambwright.services.env_files import EnvSource
    from lambwright.services.gateway import LambdaGateway
    from lambwright.services.lookups import LookupReader, Lookups


@dataclass(frozen=True)
class Problem:
    """
    One finding of ``validate``.

    Args:
        level: ``error`` fails validation; ``warning`` is only reported.
        message: What is wrong. Problems from resolving placeholders are already
            masked; Preflight Problems carry the raw ``spec.image`` and the caller
            must mask them (``PlanService`` and the CLI do) before printing.

    """

    #: ``error`` fails validation; ``warning`` is only reported.
    level: Literal["error", "warning"]
    #: What is wrong.  Resolution Problems are masked; Preflight Problems may contain
    #: the raw ``spec.image``, so callers mask the message before printing it.
    message: str


class _SkippedLookups:
    """Stands in for the statefile: reads nothing and remembers the names asked for."""

    def __init__(self) -> None:
        """Start with no names."""
        self.names: set[str] = set()

    def load(self, replacements: Mapping[str, str]) -> LookupReader:  # noqa: ARG002
        """
        Pretend to read the state.

        Args:
            replacements: Ignored.

        Returns:
            This object, which also answers ``get``.

        """
        return self

    def get(self, name: str) -> str:
        """
        Record a Lookup and answer with a placeholder.

        Args:
            name: The ``NAME`` of ``${terraform.NAME}``.

        Returns:
            A stand-in value.

        """
        self.names.add(name)
        return f"<terraform.{name}>"

    def get_typed(self, name: str) -> object:
        """
        Record a Lookup and answer with the same stand-in as ``get``.

        Args:
            name: The ``NAME`` of ``${terraform.NAME}``.

        Returns:
            A stand-in value.

        """
        return self.get(name)

    def redact(self, text: str) -> str:
        """
        Return the text unchanged; nothing was read.

        Args:
            text: Any text.

        Returns:
            The same text.

        """
        return text


class RecordingLookups:
    """Passes reads to the real Lookups and keeps the values for redaction."""

    def __init__(self, inner: Lookups) -> None:
        """Wrap the real Lookups."""
        self._inner = inner
        self.values: LookupReader | None = None

    def load(self, replacements: Mapping[str, str]) -> LookupReader:
        """
        Read the state once and keep what was read.

        Args:
            replacements: Replacements for the statefile URL.

        Returns:
            The declared Lookups.

        """
        self.values = self._inner.load(replacements)
        return self.values

    def redact(self, text: str) -> str:
        """
        Mask sensitive values.

        Args:
            text: Any text that may contain Lookup values.

        Returns:
            The text with sensitive values masked.

        """
        return self.values.redact(text) if self.values else text


def validation_locations(exc: ValidationError) -> str:
    """
    Summarise a validation failure by field and message only.

    Args:
        exc: The failure; its input values are deliberately left out.

    Returns:
        ``field: message`` pairs.

    """
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
    )


class ValidateService:
    """
    Reports what would stop ``release`` from working, and changes nothing.

    Args:
        lookups: Reads the statefile; needed only for ``terraform=True``.
        gateway: Reads Lambda; needed only for ``shells=True``.

    """

    def __init__(
        self,
        lookups: Lookups | None = None,
        gateway: LambdaGateway | None = None,
    ) -> None:
        """Hold the collaborators."""
        #: Records what the Lookups read, so their values can be masked.
        self._recording = RecordingLookups(lookups) if lookups else None
        self._gateway = gateway

    def redact(self, text: str) -> str:
        """
        Mask the sensitive Lookup values read by the last ``check``.

        Args:
            text: Any text that may contain Lookup values.

        Returns:
            The text with sensitive values masked.

        """
        return self._recording.redact(text) if self._recording else text

    def check(  # noqa: PLR0913
        self,
        config: Config,
        environment: str,
        version: str,
        env: EnvSource | None = None,
        *,
        terraform: bool = False,
        shells: bool = False,
    ) -> list[Problem]:
        """
        Check the file for one Environment.

        Args:
            config: The loaded file.
            environment: Environment name.
            version: The project version.
            env: Each Function's values for ``${env.X}``, from its Env files.

        Keyword Args:
            terraform: Read the statefile and check ``${terraform.*}``; otherwise
                those are reported as not checked.
            shells: Check each Function's Shell and ``live`` Alias in AWS.

        Returns:
            Every problem found; empty when all is well.

        """
        problems: list[Problem] = []
        specs = self._resolve(config, environment, version, env, terraform, problems)
        if specs is not None and shells and self._gateway is not None:
            problems.extend(self._check_shells(config, environment, specs))
        return problems

    def _resolve(  # noqa: PLR0913, PLR0917
        self,
        config: Config,
        environment: str,
        version: str,
        env: EnvSource | None,
        terraform: bool,
        problems: list[Problem],
    ) -> list[FunctionSpec] | None:
        """
        Resolve every placeholder, recording a failure as a problem.

        Args:
            config: The loaded file.
            environment: Environment name.
            version: The project version.
            env: Each Function's values for ``${env.X}``.
            terraform: Whether to read the statefile.
            problems: Where problems are appended.

        Returns:
            The specs, or ``None`` if resolution failed or a function name is
            not one AWS Lambda accepts (every Function's is reported).

        """
        if environment in config.environments:
            names = check_project_name(config.project) + [
                text
                for fn in config.functions
                for text in check_function_name(config.project, fn, environment)
            ]
            if names:
                problems.extend(Problem("error", text) for text in names)
                return None
        skipped = _SkippedLookups()
        recording = self._recording
        use_real = terraform and recording is not None
        lookups: Lookups | None = recording if use_real else skipped
        if config.terraform is None:
            lookups = None
        try:
            specs = resolve(config, environment, version, env, lookups)
        except ConfigurationError as exc:
            text = recording.redact(str(exc)) if recording else str(exc)
            problems.append(Problem("error", text))
            return None
        except ValidationError as exc:
            problems.append(
                Problem("error", f"invalid function: {validation_locations(exc)}")
            )
            return None
        problems.extend(
            Problem("warning", f"${{terraform.{n}}} not checked (use --terraform)")
            for n in sorted(skipped.names)
        )
        return specs

    def _check_shells(
        self, config: Config, environment: str, specs: list[FunctionSpec]
    ) -> list[Problem]:
        """
        Check each Shell and ``live`` Alias, and list Functions the file lacks.

        Args:
            config: The loaded file.
            environment: Environment name.
            specs: The resolved Functions.

        Returns:
            The problems found.

        """
        assert self._gateway is not None  # noqa: S101
        problems: list[Problem] = []
        for spec in specs:
            name = spec.function_name
            if not self._gateway.function_exists(name):
                problems.append(Problem("error", f"Shell {name} does not exist"))
                continue
            try:
                self._gateway.get_alias(name, "live")
            except LookupError:
                problems.append(Problem("error", f"{name} has no live Alias"))
        suffix = f"-{environment}"
        known = {s.function_name for s in specs}
        problems.extend(
            Problem("warning", f"{n} is in AWS but not in the file")
            for n in self._gateway.list_function_names(f"{config.project}-")
            if n.endswith(suffix) and n not in known
        )
        return problems
