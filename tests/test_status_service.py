"""``StatusService``: where live points, read-only."""

from __future__ import annotations

import pytest

from lambwright.exc import ReleaseError
from lambwright.models.config import FunctionSpec
from lambwright.services.gateway import AliasState, LiveConfiguration
from lambwright.services.status_service import FunctionStatus, StatusService

SPEC = FunctionSpec(
    name="h",
    function_name="p-h-test",
    image="r/p:1.0.0",
    command=["x"],
    description="d",
    memory=256,
    timeout=30,
    ephemeral_storage=512,
    environment={},
)


#: The Alias a ``ReadOnlyGateway`` answers with unless told otherwise.
DEFAULT_ALIAS = AliasState("3", {"4": 0.1})


class ReadOnlyGateway:
    """Answers reads; any other attribute (a write) fails the test."""

    def __init__(self, alias=DEFAULT_ALIAS, versions=("2", "10", "3")):
        self.alias = alias
        self.versions = list(versions)

    def get_alias(self, name, alias):
        if self.alias is None:
            msg = f"alias {alias} does not exist on {name}"
            raise LookupError(msg)
        return self.alias

    def list_versions(self, name):
        return sorted(self.versions, key=int)

    def get_live_configuration(self, name):
        return LiveConfiguration("$LATEST", "r/p:0.9", [], 1, 1, 1, {})

    def __getattr__(self, name):
        def fail(*args, **kwargs):
            msg = f"unexpected call to {name}"
            raise AssertionError(msg)

        return fail


def test_status_reports_live_version_and_routing():
    [st] = StatusService(ReadOnlyGateway()).status([SPEC])
    assert st == FunctionStatus("p-h-test", "3", {"4": 0.1}, "r/p:0.9", st.versions)


def test_status_routing_empty_when_none():
    [st] = StatusService(ReadOnlyGateway(AliasState("3"))).status([SPEC])
    assert st.routing == {}


def test_status_lists_published_versions_ascending():
    [st] = StatusService(ReadOnlyGateway()).status([SPEC])
    assert st.versions == ["2", "3", "10"]


def test_status_missing_alias_raises_release_error():
    with pytest.raises(ReleaseError, match="alias live does not exist"):
        StatusService(ReadOnlyGateway(None)).status([SPEC])
