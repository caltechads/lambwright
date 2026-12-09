"""The exact AWS arguments BotocraftGateway sends, via botocore's Stubber.

The Stubber validates every request against botocore's service model, so a parameter the
API would reject (unknown names, wrong types, out-of-range values) fails here.
"""

from __future__ import annotations

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber

from lambwright.models.config import FunctionSpec
from lambwright.services.gateway import BotocraftGateway

SPEC = FunctionSpec(
    name="h",
    function_name="p-h-test",
    image="r/p:1",
    command=["p.functions.h.handler"],
    description="d",
    memory=256,
    timeout=30,
    ephemeral_storage=512,
    environment={},
)


@pytest.fixture
def gw():
    session = boto3.Session(
        aws_access_key_id="x",
        aws_secret_access_key="x",
        region_name="us-west-2",  # noqa: S106
    )
    g = BotocraftGateway.__new__(BotocraftGateway)
    from botocraft.services.lambda_ import LambdaAlias, LambdaFunction

    g._fns = LambdaFunction.objects.using(session)
    g._aliases = LambdaAlias.objects.using(session)
    return g


def test_update_configuration_sends_only_owned_fields(gw):
    with Stubber(gw._fns.client) as stub:
        stub.add_response(
            "update_function_configuration",
            {"FunctionName": SPEC.function_name},
            {
                "FunctionName": "p-h-test",
                "Description": "d",
                "MemorySize": 256,
                "Timeout": 30,
                "EphemeralStorage": {"Size": 512},
                "Environment": {"Variables": {}},
                "ImageConfig": {"Command": ["p.functions.h.handler"]},
            },
        )
        gw.update_configuration(SPEC)  # Stubber fails on any extra or invalid argument
        stub.assert_no_pending_responses()


@pytest.mark.parametrize("routing", [None, {"3": 0.1}])
def test_alias_update_always_sends_routing(gw, routing):
    with Stubber(gw._aliases.client) as stub:
        stub.add_response(
            "get_alias",
            {
                "AliasArn": "arn:aws:lambda:us-west-2:123456789012:function:f:live",
                "Name": "live",
                "FunctionVersion": "2",
            },
            {"FunctionName": "f", "Name": "live"},
        )
        stub.add_response(
            "update_alias",
            {"Name": "live", "FunctionVersion": "3"},
            {
                "FunctionName": "f",
                "Name": "live",
                "FunctionVersion": "3",
                "RoutingConfig": {"AdditionalVersionWeights": routing or {}},
            },
        )
        gw.set_alias("f", "live", "3", routing)
        stub.assert_no_pending_responses()


def test_function_exists_true(gw):
    with Stubber(gw._fns.client) as stub:
        stub.add_response(
            "get_function_configuration",
            {"FunctionName": "p-h-test"},
            {"FunctionName": "p-h-test"},
        )
        assert gw.function_exists("p-h-test") is True
        stub.assert_no_pending_responses()


def test_function_exists_false_on_not_found(gw):
    with Stubber(gw._fns.client) as stub:
        stub.add_client_error("get_function_configuration", "ResourceNotFoundException")
        assert gw.function_exists("p-h-test") is False


def test_function_exists_reraises_other_errors(gw):
    with Stubber(gw._fns.client) as stub:
        stub.add_client_error("get_function_configuration", "AccessDeniedException")
        with pytest.raises(ClientError):
            gw.function_exists("p-h-test")


def test_list_function_names_pages_and_filters_prefix(gw):
    with Stubber(gw._fns.client) as stub:
        stub.add_response(
            "list_functions",
            {
                "Functions": [{"FunctionName": "p-b-test"}, {"FunctionName": "x-1"}],
                "NextMarker": "m",
            },
            {},
        )
        stub.add_response(
            "list_functions",
            {
                "Functions": [
                    {"FunctionName": "p-a-test"},
                    {"FunctionName": "p-c-prod"},
                    {"FunctionName": "q-d-test"},
                ]
            },
            {"Marker": "m"},
        )
        assert gw.list_function_names("p-") == [
            "p-a-test",
            "p-b-test",
            "p-c-prod",
        ]
        stub.assert_no_pending_responses()


def test_missing_alias_is_lookup_error(gw):
    with Stubber(gw._aliases.client) as stub:
        stub.add_client_error("get_alias", "ResourceNotFoundException")
        with pytest.raises(LookupError, match="alias live does not exist"):
            gw.get_alias("p-h-test", "live")


def test_other_alias_error_is_reraised(gw):
    with Stubber(gw._aliases.client) as stub:
        stub.add_client_error("get_alias", "AccessDeniedException")
        with pytest.raises(ClientError):
            gw.get_alias("p-h-test", "live")
