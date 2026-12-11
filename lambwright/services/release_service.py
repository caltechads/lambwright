"""Release, Promote and Demote one Function at a time."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from lambwright.exc import ConflictError, PreflightError, ReleaseError
from lambwright.services.vpc_binding import VpcBindingClassifier

if TYPE_CHECKING:
    from collections.abc import Callable

    from lambwright.models.config import FunctionSpec
    from lambwright.services.gateway import LambdaGateway
    from lambwright.services.preflight import Preflight
    from lambwright.services.secret_pinner import SecretPinner

#: The Alias that Triggers target.
LIVE = "live"


@dataclass(frozen=True)
class ReleaseResult:
    """What a Release did to one Function."""

    function: str
    #: The Version created.
    version: str
    #: The Version live before the Release.
    previous: str
    #: Whether ``live`` now points at ``version``.
    promoted: bool


class ReleaseService:
    """
    Make Versions and move ``live``.

    Args:
        gateway: The Lambda calls.
        progress: Called with one line per step.
        sleep: Used between gradual Steps; replaceable in tests.
        preflight: Checks run before a Release writes anything; ``None`` skips them.
        redact: Masks sensitive Lookup values in every message the service emits.
        pinner: Pins ``ssm:`` references to current versions; ``None`` skips pinning.
        classifier: Compares the ``vpc:`` block with the live binding; ``None`` uses
            a default :py:class:`VpcBindingClassifier`.

    """

    def __init__(  # noqa: PLR0913, PLR0917
        self,
        gateway: LambdaGateway,
        progress: Callable[[str], None] = lambda _: None,
        sleep: Callable[[float], None] = time.sleep,
        preflight: Preflight | None = None,
        redact: Callable[[str], str] = str,
        pinner: SecretPinner | None = None,
        classifier: VpcBindingClassifier | None = None,
    ) -> None:
        """Store the collaborators."""
        self._gw = gateway
        self._progress = progress
        self._redact = redact
        self._sleep = sleep
        self._preflight = preflight
        #: Pins ``ssm:`` references at Release; ``None`` skips pinning.
        self._pinner = pinner
        #: Decides whether a Release sends ``VpcConfig`` and what it reports.
        self._classifier = classifier or VpcBindingClassifier()

    def _say(self, text: str) -> None:
        """
        Report one step with sensitive Lookup values masked.

        Args:
            text: The progress line.

        """
        self._progress(self._redact(text))

    def release(
        self,
        spec: FunctionSpec,
        *,
        promote: bool = True,
        expect_live: str | None = None,
        steps: list[int] | None = None,
        interval: float = 60,
    ) -> ReleaseResult:
        """
        Create a Version of one Function and, unless told not to, promote it.

        Preflight's read-only checks run first, then Secrets are pinned; both
        happen before any mutating Lambda call.

        Args:
            spec: The Function for the Environment.

        Keyword Args:
            promote: Move ``live`` to the new Version.
            expect_live: Refuse if ``live`` is not this Version.
            steps: Traffic percentages for a gradual Promote; instant if empty.
            interval: Seconds between Steps.

        Returns:
            What happened.

        Raises:
            ConflictError: If ``expect_live`` does not match.
            ReleaseError: If a Secret parameter is missing, or the Function or its
                ``live`` Alias is missing.
            PreflightError: If Preflight finds errors.

        """
        name = spec.function_name
        self._run_preflight(spec)
        if self._pinner is not None:
            spec = self._pinner.pin(spec)
        try:
            previous = self._gw.get_alias(name, LIVE).version
        except LookupError as exc:
            raise ReleaseError(str(exc)) from exc
        if expect_live is not None and previous != expect_live:
            msg = f"{name}: live is {previous}, expected {expect_live}"
            raise ConflictError(msg)
        self._say(f"{name}: update code -> {spec.image}")
        self._gw.update_code(name, spec.image)
        self._gw.wait_updated(name)
        self._configure(spec)
        version = self._gw.publish_version(name, spec.description)
        self._gw.wait_version_active(name, version)
        self._say(f"{name}: published version {version}")
        if promote:
            self.promote(name, version, steps=steps, interval=interval)
        return ReleaseResult(name, version, previous, promoted=promote)

    def _configure(self, spec: FunctionSpec) -> None:
        """
        Update ``$LATEST``'s configuration, binding or unbinding its VPC if needed.

        The live binding is read after the image update, so the comparison is
        against what the Function has now.

        Args:
            spec: The Function for the Environment.

        Raises:
            ReleaseError: If the Function is missing, or Lambda refuses or fails
                the update.

        """
        name = spec.function_name
        try:
            live = self._gw.get_live_configuration(name)
        except LookupError as exc:
            raise ReleaseError(str(exc)) from exc
        change = self._classifier.classify(spec.vpc, live)
        if change.kind:
            self._say(f"{name}: {change.kind} vpc")
        self._say(f"{name}: update configuration")
        self._gw.update_configuration(spec, send_vpc=change.send)
        self._gw.wait_updated(name, vpc_change=change.send)

    def _run_preflight(self, spec: FunctionSpec) -> None:
        """
        Stop the Release if Preflight reports any error.

        Args:
            spec: The Function for the Environment.

        Raises:
            PreflightError: Listing every error together (exit code 2, like plan).

        """
        if self._preflight is None:
            return
        errors = [p.message for p in self._preflight.run(spec) if p.level == "error"]
        if errors:
            msg = self._redact(
                f"{spec.function_name}: preflight failed: " + "; ".join(errors)
            )
            raise PreflightError(msg)

    def promote(
        self,
        function_name: str,
        version: str,
        *,
        steps: list[int] | None = None,
        interval: float = 60,
    ) -> None:
        """
        Move ``live`` to ``version``.

        Args:
            function_name: The Lambda function name.
            version: The target Version.

        Keyword Args:
            steps: Percentages of traffic sent to ``version``, ending in 100.
            interval: Seconds between Steps.

        Raises:
            ReleaseError: If ``steps`` is not increasing and ending in 100.

        """
        current = self._gw.get_alias(function_name, LIVE).version
        if current == version:
            self._say(f"{function_name}: live already {version}")
            return
        if steps:
            if steps != sorted(set(steps)) or steps[-1] != 100 or steps[0] <= 0:  # noqa: PLR2004
                msg = "steps must increase and end at 100, e.g. 10,50,100"
                raise ReleaseError(msg)
            for pct in steps[:-1]:
                self._gw.set_alias(function_name, LIVE, current, {version: pct / 100})
                self._say(f"{function_name}: {pct}% -> {version}")
                self._sleep(interval)
        self._gw.set_alias(function_name, LIVE, version)
        self._say(f"{function_name}: live -> {version}")

    def demote(self, function_name: str, version: str | None = None) -> str:
        """
        Move ``live`` back, to ``version`` or the Version just before the live one.

        Args:
            function_name: The Lambda function name.
            version: A specific earlier Version.

        Returns:
            The Version now live.

        Raises:
            ReleaseError: If there is no earlier Version.

        """
        state = self._gw.get_alias(function_name, LIVE)
        target = version
        if target is None:
            earlier = [
                v
                for v in self._gw.list_versions(function_name)
                if int(v) < int(state.version)
            ]
            if not earlier:
                msg = f"{function_name}: no version before {state.version}"
                raise ReleaseError(msg)
            target = earlier[-1]
        self._gw.set_alias(function_name, LIVE, target)
        self._say(f"{function_name}: live -> {target}")
        return target
