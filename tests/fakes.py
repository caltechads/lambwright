"""Shared in-memory fakes."""

from __future__ import annotations

import json

from lambwright.exc import ConflictError
from lambwright.services.gateway import AliasAlarm, AliasState, LiveConfiguration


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


class FakeGateway:
    """Records calls; Versions 1 and 2 exist, live is 2."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.versions = ["1", "2"]
        self.alias = AliasState("2")
        #: RevisionIds sent on alias writes; an empty revision is not recorded.
        self.revisions: list[str] = []
        #: How many times ``get_alias`` has been called.
        self.get_count = 0
        #: A revision ``set_alias`` rejects without writing; ``None`` rejects none.
        self.reject_revision: str | None = None
        #: Tags on the Function, keyed by tag name.
        self.tags: dict[str, str] = {}
        #: Tag and untag calls, in order: ``("tag", arn, tags)`` or
        #: ``("untag", arn, keys)``.
        self.tag_calls: list[tuple] = []
        #: The caller ARN ``caller_arn`` returns; ``None`` when it is unknown.
        self.caller: str | None = None
        #: Raised by ``caller_arn`` instead of returning ``caller``.
        self.caller_error: BaseException | None = None
        #: How many times ``caller_arn`` has been called.
        self.caller_calls = 0
        #: Raised by ``tag_keys`` instead of storing the tags.
        self.tag_error: BaseException | None = None
        #: Raised by ``untag_keys`` after the call is recorded.
        self.untag_error: BaseException | None = None
        #: What ``get_environment`` returns: the live Version's variables.
        self.live_environment: dict[str, str] = {}
        #: What ``get_live_configuration`` returns; tests replace it.
        self.live = LiveConfiguration(
            version="$LATEST",
            image_uri=None,
            command=[],
            memory=256,
            timeout=30,
            ephemeral_storage=512,
            environment={},
        )

    def get_live_configuration(self, n):
        return self.live

    def get_environment(self, n, a):
        return dict(self.live_environment)

    def update_code(self, n, image):
        self.calls.append(("code", image))

    def update_configuration(self, spec, *, send_vpc):
        self.calls.append(("config", spec.memory, send_vpc))

    def wait_updated(self, n, *, vpc_change=False):
        self.calls.append(("wait", vpc_change))

    def publish_version(self, n, d):
        self.versions.append(str(len(self.versions) + 1))
        self.calls.append(("publish", self.versions[-1]))
        return self.versions[-1]

    def wait_version_active(self, n, v):
        self.calls.append(("active", v))

    def get_alias(self, n, a):
        self.get_count += 1
        return self.alias

    def set_alias(self, n, a, v, routing=None, *, revision: str = ""):
        if self.reject_revision is not None and revision == self.reject_revision:
            msg = f"{n}: live was changed, so it was not updated"
            raise ConflictError(msg)
        self.calls.append(("alias", v, routing))
        if not revision:
            self.alias = AliasState(v, routing or {})
            return ""
        self.revisions.append(revision)
        new = f"r{len(self.revisions)}"
        self.alias = AliasState(v, routing or {}, revision=new, arn=self.alias.arn)
        return new

    def list_versions(self, n):
        return self.versions

    def function_exists(self, n):
        return True

    def list_function_names(self, prefix):
        return []

    def update_status(self, n):
        return "Successful"

    def tag_keys(self, function_arn, tags):
        if self.tag_error is not None:
            raise self.tag_error
        stored = dict(tags)
        self.tag_calls.append(("tag", function_arn, stored))
        self.tags.update(stored)

    def untag_keys(self, function_arn, keys):
        recorded = list(keys)
        self.tag_calls.append(("untag", function_arn, recorded))
        if self.untag_error is not None:
            raise self.untag_error
        for key in recorded:
            self.tags.pop(key, None)

    def list_tags(self, function_arn):
        return dict(self.tags)

    def caller_arn(self):
        self.caller_calls += 1
        if self.caller_error is not None:
            raise self.caller_error
        return self.caller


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
