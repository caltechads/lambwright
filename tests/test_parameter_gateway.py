"""BotocraftParameterGateway's exact SSM requests, via botocore's Stubber."""

from __future__ import annotations

import boto3
import pytest
from botocore.stub import Stubber

from lambwright.exc import ConfigurationError
from lambwright.services.gateway import (
    BotocraftParameterGateway,
    StoredParameter,
)
from tests.fakes import FakeParameterGateway

KEY = "arn:aws:kms:us-west-2:123456789012:key/abc"
NAME = "/p/test/token"


@pytest.fixture
def gw():
    session = boto3.Session(
        aws_access_key_id="x", aws_secret_access_key="x", region_name="us-west-2"
    )
    from botocraft.services.ssm import Parameter

    g = BotocraftParameterGateway.__new__(BotocraftParameterGateway)
    g._params = Parameter.objects.using(session)
    return g


def _found(version=1):
    return {
        "Parameters": [
            {"Name": NAME, "Type": "SecureString", "Value": "old", "Version": version}
        ]
    }


GET_PARAMS = {"Names": [NAME], "WithDecryption": True}


def test_parameter_model_is_secure_string_only():
    model = BotocraftParameterGateway.parameter_model(NAME, "s3cret")
    assert model.Name == NAME
    assert model.Value == "s3cret"
    assert model.Type == "SecureString"
    assert not model.Tags
    assert model.model_dump(exclude_none=True, by_alias=True) == {
        "Name": NAME,
        "Value": "s3cret",
        "Type": "SecureString",
        "DataType": "text",
        "Tags": [],
    }


def test_put_creates_with_key_id_when_missing(gw):
    with Stubber(gw._params.client) as stub:
        stub.add_response(
            "get_parameters",
            {"Parameters": [], "InvalidParameters": [NAME]},
            GET_PARAMS,
        )
        stub.add_response(
            "put_parameter",
            {"Version": 1},
            {
                "Name": NAME,
                "Value": "s3cret",
                "Type": "SecureString",
                "KeyId": KEY,
                "Overwrite": False,
                "DataType": "text",
            },
        )
        assert gw.put(NAME, "s3cret", KEY) == 1
        stub.assert_no_pending_responses()


def test_put_updates_with_key_id_when_present(gw):
    with Stubber(gw._params.client) as stub:
        stub.add_response("get_parameters", _found(1), GET_PARAMS)
        stub.add_response(
            "put_parameter",
            {"Version": 2},
            {
                "Name": NAME,
                "Value": "s3cret",
                "Type": "SecureString",
                "KeyId": KEY,
                "Overwrite": True,
                "DataType": "text",
            },
        )
        assert gw.put(NAME, "s3cret", KEY) == 2
        stub.assert_no_pending_responses()


def test_get_returns_none_when_missing(gw):
    with Stubber(gw._params.client) as stub:
        stub.add_response(
            "get_parameters",
            {"Parameters": [], "InvalidParameters": [NAME]},
            GET_PARAMS,
        )
        assert gw.get(NAME) is None


def test_get_returns_none_on_parameter_not_found_error(gw):
    with Stubber(gw._params.client) as stub:
        stub.add_client_error("get_parameters", "ParameterNotFound")
        assert gw.get(NAME) is None


def test_get_returns_value_and_version(gw):
    with Stubber(gw._params.client) as stub:
        stub.add_response("get_parameters", _found(7), GET_PARAMS)
        got = gw.get(NAME)
    assert got == StoredParameter(value="old", version=7)
    assert "old" not in repr(got)


def test_delete_calls_delete_parameter(gw):
    with Stubber(gw._params.client) as stub:
        stub.add_response("delete_parameter", {}, {"Name": NAME})
        gw.delete(NAME)
        stub.assert_no_pending_responses()


def test_write_error_never_contains_value(gw):
    with Stubber(gw._params.client) as stub:
        stub.add_response(
            "get_parameters",
            {"Parameters": [], "InvalidParameters": [NAME]},
            GET_PARAMS,
        )
        stub.add_client_error("put_parameter", "AccessDeniedException")
        with pytest.raises(ConfigurationError) as exc:
            gw.put(NAME, "s3cret-value", KEY)
    assert "s3cret-value" not in str(exc.value)
    assert NAME in str(exc.value)


def test_fake_versions_and_repr():
    fake = FakeParameterGateway()
    assert fake.get(NAME) is None
    assert fake.put(NAME, "a", KEY) == 1
    assert fake.put(NAME, "b", KEY) == 2
    assert fake.get(NAME) == StoredParameter("b", 2)
    assert fake.get_version(NAME, 1).value == "a"
    assert fake.puts == [(NAME, KEY), (NAME, KEY)]
    assert "a" not in repr(fake).replace("FakeParameterGateway", "").replace(
        "names", ""
    ).replace(NAME, "")
    fake.delete(NAME)
    assert fake.get(NAME) is None


def test_lazy_gateway_builds_the_real_one_on_first_use_only():
    from lambwright.services.gateway import LazyParameterGateway

    built = []

    def factory():
        built.append(1)
        return FakeParameterGateway()

    lazy = LazyParameterGateway(factory)
    assert built == []
    assert lazy.put(NAME, "v", KEY) == 1
    assert lazy.get(NAME).version == 1
    lazy.delete(NAME)
    assert lazy.get(NAME) is None
    assert built == [1]
