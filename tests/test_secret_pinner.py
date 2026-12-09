"""Pinning ``ssm:<path>`` references to the current Parameter version."""

from __future__ import annotations

import pytest

from lambwright.exc import ReleaseError
from lambwright.models.config import FunctionSpec
from lambwright.services.secret_pinner import SecretPinner
from tests.fakes import FakeParameterGateway


def make_spec(environment: dict[str, str]) -> FunctionSpec:
    return FunctionSpec(
        name="hello",
        function_name="p-hello-test",
        image="r/p:1.0.0",
        command=["p.functions.hello.handler"],
        description="d",
        memory=256,
        timeout=30,
        ephemeral_storage=512,
        environment=environment,
    )


def gateway() -> FakeParameterGateway:
    gw = FakeParameterGateway()
    gw.put("/p/test/db", "v1", "arn")
    gw.put("/p/test/db", "v2", "arn")
    gw.put("/p/test/key", "k1", "arn")
    return gw


def test_pins_ssm_references_to_current_version():
    spec = make_spec({"DB": "ssm:/p/test/db", "KEY": "ssm:/p/test/key"})
    pinned = SecretPinner(gateway()).pin(spec)
    assert pinned.environment == {"DB": "ssm:/p/test/db:2", "KEY": "ssm:/p/test/key:1"}
    assert spec.environment["DB"] == "ssm:/p/test/db"


def test_already_pinned_value_is_unchanged():
    spec = make_spec({"DB": "ssm:/p/test/db:1"})
    assert SecretPinner(gateway()).pin(spec).environment == {"DB": "ssm:/p/test/db:1"}


def test_non_ssm_values_are_unchanged():
    env = {"A": "plain", "B": "ssm:relative", "C": "arn:aws:x"}
    assert SecretPinner(gateway()).pin(make_spec(env)).environment == env


def test_missing_parameter_raises_naming_path():
    with pytest.raises(ReleaseError, match="/p/test/nope"):
        SecretPinner(gateway()).pin(make_spec({"X": "ssm:/p/test/nope"}))


def test_each_distinct_path_is_looked_up_once():
    class Counting(FakeParameterGateway):
        def __init__(self):
            super().__init__()
            self.calls = 0

        def get(self, name):
            self.calls += 1
            return super().get(name)

    gw = Counting()
    gw.put("/p/test/db", "v", "arn")
    spec = make_spec({"A": "ssm:/p/test/db", "B": "ssm:/p/test/db"})
    SecretPinner(gw).pin(spec)
    assert gw.calls == 1


def test_already_pinned_value_is_not_looked_up():
    class Forbidden(FakeParameterGateway):
        def get(self, name):
            msg = f"unexpected lookup of {name}"
            raise AssertionError(msg)

    spec = make_spec({"DB": "ssm:/p/test/db:3"})
    assert SecretPinner(Forbidden()).pin(spec).environment == {"DB": "ssm:/p/test/db:3"}
