"""Shared in-memory fakes."""

from __future__ import annotations

import json

from lambwright.services.gateway import AliasAlarm


class FakeStateGateway:
    """Serves Terraform state JSON and records reads."""

    def __init__(self, outputs: dict[str, dict] | None = None) -> None:
        self.state = json.dumps({"outputs": outputs or {}}).encode()
        self.calls: list[tuple[str, str, str | None, str | None]] = []

    def read(self, bucket, key, profile, region) -> bytes:
        self.calls.append((bucket, key, profile, region))
        return self.state


class FakeParameterGateway:
    """In-memory ``ParameterGateway``; never shows values in its repr."""

    def __init__(self) -> None:
        self._history: dict[str, list[str]] = {}
        #: Every ``put`` as ``(name, kms_key_arn)``.
        self.puts: list[tuple[str, str]] = []

    def __repr__(self) -> str:
        return f"FakeParameterGateway(names={sorted(self._history)})"

    def get(self, name):
        from lambwright.services.gateway import StoredParameter

        versions = self._history.get(name)
        if not versions:
            return None
        return StoredParameter(value=versions[-1], version=len(versions))

    def get_version(self, name, version):
        from lambwright.services.gateway import StoredParameter

        versions = self._history.get(name, [])
        if not 1 <= version <= len(versions):
            return None
        return StoredParameter(value=versions[version - 1], version=version)

    def put(self, name, value, kms_key_arn) -> int:
        self.puts.append((name, kms_key_arn))
        versions = self._history.setdefault(name, [])
        versions.append(value)
        return len(versions)

    def delete(self, name) -> None:
        self._history.pop(name, None)


def configured(raw: dict) -> dict:
    """Return ``raw`` with a handler on every Function that has none."""
    functions = {
        name: {"handler": f"app.functions.{name}.handler", **fn}
        for name, fn in raw.get("functions", {}).items()
    }
    return {**raw, "functions": functions}


def alarm(
    name: str = "x-errors",
    state: str = "OK",
    period: int | None = 60,
    periods: int | None = 1,
) -> AliasAlarm:
    """Return an ``AliasAlarm`` with the given fields."""
    return AliasAlarm(name, state, period, periods)


class FakeCloudWatchGateway:
    """
    In-memory ``CloudWatchGateway``.

    Each reading is a list of alarms or an exception to raise. Readings are served
    in order and the last one repeats; with none, the answer is ``[]``.
    """

    def __init__(self, *readings: list[AliasAlarm] | Exception) -> None:
        self._readings = list(readings)
        #: The ``function_name`` of every ``alias_alarms`` call.
        self.calls: list[str] = []

    def alias_alarms(self, function_name: str) -> list[AliasAlarm]:
        self.calls.append(function_name)
        if not self._readings:
            return []
        reading = (
            self._readings.pop(0) if len(self._readings) > 1 else self._readings[0]
        )
        if isinstance(reading, Exception):
            raise reading
        return reading
