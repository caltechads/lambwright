"""Say what ``release`` would change, without changing anything."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from lambwright.services.secret_pinner import SSM_REFERENCE
from lambwright.services.validate_service import Problem
from lambwright.services.vpc_binding import VpcBindingClassifier

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from lambwright.models.config import FunctionSpec
    from lambwright.services.gateway import LambdaGateway, LiveConfiguration
    from lambwright.services.preflight import Preflight

#: Shown for an environment variable that is absent on one side.
UNSET = "<unset>"


def _same_value(new: str | None, old: str | None) -> bool:
    """
    Say whether a variable Release would send equals the live one.

    Release pins an ``ssm:<path>`` reference to ``ssm:<path>:<n>`` before it
    writes, so an unpinned reference equals any live pin of the same path.

    Args:
        new: The value in the spec, or ``None`` if absent.
        old: The live value, or ``None`` if absent.

    Returns:
        ``True`` if Release would leave the variable as it is.

    """
    if new == old:
        return True
    spec = SSM_REFERENCE.match(new or "")
    live = SSM_REFERENCE.match(old or "")
    return bool(
        spec
        and live
        and spec["ver"] is None
        and live["ver"] is not None
        and spec["path"] == live["path"]
    )


@dataclass(frozen=True)
class PlanChange:
    """
    One field Release would change.

    Args:
        function: The Lambda function name.
        field: The field; ``environment.NAME`` for one variable.
        old: The live value, as text, with sensitive Lookup values masked.
        new: The value Release would send, masked the same way.
        kind: ``added``, ``removed`` or ``changed`` for an environment variable
            (whose values are always ``***``); empty for other fields.

    """

    #: The Lambda function name.
    function: str
    #: The field; ``environment.NAME`` for one variable.
    field: str
    #: The live value, as text, with sensitive Lookup values masked.
    old: str
    #: The value Release would send, masked the same way.
    new: str
    #: ``added``, ``removed`` or ``changed`` for an environment variable; else empty.
    kind: str = ""


@dataclass(frozen=True)
class PlanResult:
    """
    The outcome of a plan.

    Args:
        changes: What Release would change.
        problems: Preflight findings, with sensitive Lookup values masked.
        notes: Things the plan could not compare, as printable lines.

    """

    #: What Release would change.
    changes: list[PlanChange] = field(default_factory=list)
    #: Preflight findings, with sensitive Lookup values masked.
    problems: list[Problem] = field(default_factory=list)
    #: Things the plan could not compare, as printable lines.
    notes: list[str] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        """Whether Preflight found an error."""
        return any(p.level == "error" for p in self.problems)


class PlanService:
    """
    Compares what Release would send with each Function's live configuration.

    Only reads from Lambda; never writes.

    Args:
        gateway: The Lambda calls.
        preflight: The checks Release runs first.
        redact: Masks sensitive Lookup values in text; applied to every value
            and message in the result.
        classifier: The comparison of a ``vpc:`` block with the live binding;
            the one Release uses.  Defaults to a new ``VpcBindingClassifier``.

    """

    def __init__(
        self,
        gateway: LambdaGateway,
        preflight: Preflight,
        redact: Callable[[str], str] | None = None,
        classifier: VpcBindingClassifier | None = None,
    ) -> None:
        """Hold the collaborators."""
        self._gateway = gateway
        self._preflight = preflight
        self._redact = redact or (lambda text: text)
        #: The comparison of a ``vpc:`` block with the live binding.
        self._classifier = classifier or VpcBindingClassifier()

    def plan(self, specs: Sequence[FunctionSpec]) -> PlanResult:
        """
        Compute the changes and Preflight problems for each Function.

        Args:
            specs: The Functions for the Environment.

        Returns:
            Changed fields only, plus every Preflight problem.  A Function whose
            Shell is missing contributes problems but no changes.

        """
        result = PlanResult()
        for spec in specs:
            result.problems.extend(
                Problem(p.level, self._redact(p.message))
                for p in self._preflight.run(spec)
            )
            try:
                live = self._gateway.get_live_configuration(spec.function_name)
            except LookupError:
                continue
            result.changes.extend(self._diff(spec, live))
            result.changes.extend(self._vpc_diff(spec, live))
            result.changes.extend(self._env_diff(spec, live))
            if live.image_uri is None:
                result.notes.append(
                    self._redact(
                        f"{spec.function_name} image: not compared (live image not "
                        f"readable via botocraft); will release {spec.image}"
                    )
                )
        return result

    def _diff(self, spec: FunctionSpec, live: LiveConfiguration) -> list[PlanChange]:
        """
        Compare one Function with its live configuration.

        Args:
            spec: What Release would send.
            live: What is configured now.

        Returns:
            One change per field that differs.

        """
        pairs: list[tuple[str, object, object]] = [
            ("memory", live.memory, spec.memory),
            ("timeout", live.timeout, spec.timeout),
            ("ephemeral_storage", live.ephemeral_storage, spec.ephemeral_storage),
            ("command", live.command, spec.command),
        ]
        if live.image_uri is not None:
            pairs.append(("image", live.image_uri, spec.image))
        return [
            PlanChange(
                spec.function_name,
                name,
                self._redact(str(old)),
                self._redact(str(new)),
            )
            for name, old, new in pairs
            if old != new
        ]

    def _vpc_diff(
        self, spec: FunctionSpec, live: LiveConfiguration
    ) -> list[PlanChange]:
        """
        Compare one Function's ``vpc:`` block with its live binding.

        Args:
            spec: What Release would send.
            live: What is configured now.

        Returns:
            One change per binding field whose IDs differ, as sorted lists.

        """
        return [
            PlanChange(
                spec.function_name,
                f"vpc.{name}",
                self._redact(str(old)),
                self._redact(str(new)),
            )
            for name, old, new in self._classifier.field_changes(spec.vpc, live)
        ]

    def _env_diff(
        self, spec: FunctionSpec, live: LiveConfiguration
    ) -> list[PlanChange]:
        """
        Compare environment variables by key only; values are never reported.

        An unpinned ``ssm:<path>`` in the spec equals a live ``ssm:<path>:<n>``,
        since Release pins it; the plan does not read the current version.

        Args:
            spec: What Release would send.
            live: What is configured now.

        Returns:
            One change per variable added, removed or changed, with ``***`` values.

        """
        changes = []
        for key in sorted(live.environment.keys() | spec.environment.keys()):
            old, new = live.environment.get(key), spec.environment.get(key)
            if _same_value(new, old):
                continue
            kind = "added" if old is None else "removed" if new is None else "changed"
            changes.append(
                PlanChange(
                    spec.function_name,
                    f"environment.{key}",
                    UNSET if old is None else "***",
                    UNSET if new is None else "***",
                    kind,
                )
            )
        return changes
