"""
The exact AWS arguments BotocraftGateway sends, via botocore's Stubber.

The Stubber validates every request against botocore's service model, so a parameter the
API would reject (unknown names, wrong types, out-of-range values) fails here.
"""

from __future__ import annotations

import boto3
import pytest
from botocore.exceptions import ClientError, WaiterError
from botocore.stub import Stubber

from lambwright.exc import ReleaseError
from lambwright.models.config import FunctionSpec
from lambwright.models.vpc import VpcSpec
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
BOUND = SPEC.model_copy(
    update={"vpc": VpcSpec(subnets=["subnet-1", "subnet-2"], security_groups=["sg-1"])}
)
OWNED = {
    "FunctionName": "p-h-test",
    "Description": "d",
    "MemorySize": 256,
    "Timeout": 30,
    "EphemeralStorage": {"Size": 512},
    "Environment": {"Variables": {}},
    "ImageConfig": {"Command": ["p.functions.h.handler"]},
}


@pytest.fixture
def gw():
    session = boto3.Session(
        aws_access_key_id="x",
        aws_secret_access_key="x",
        region_name="us-west-2",
    )
    g = BotocraftGateway.__new__(BotocraftGateway)
    from botocraft.services.lambda_ import LambdaAlias, LambdaFunction

    g._fns = LambdaFunction.objects.using(session)
    g._aliases = LambdaAlias.objects.using(session)
    g._vpc_wait_attempts = None
    return g


def test_update_configuration_sends_only_owned_fields(gw):
    with Stubber(gw._fns.client) as stub:
        stub.add_response(
            "update_function_configuration", {"FunctionName": SPEC.function_name}, OWNED
        )
        gw.update_configuration(SPEC, send_vpc=False)  # fails on any extra argument
        stub.assert_no_pending_responses()


def test_binding_sends_vpc_config(gw):
    expected = {
        **OWNED,
        "VpcConfig": {
            "SubnetIds": ["subnet-1", "subnet-2"],
            "SecurityGroupIds": ["sg-1"],
        },
    }
    with Stubber(gw._fns.client) as stub:
        stub.add_response(
            "update_function_configuration", {"FunctionName": "p-h-test"}, expected
        )
        gw.update_configuration(BOUND, send_vpc=True)
        stub.assert_no_pending_responses()


def test_unbinding_sends_empty_lists(gw):
    expected = {**OWNED, "VpcConfig": {"SubnetIds": [], "SecurityGroupIds": []}}
    with Stubber(gw._fns.client) as stub:
        stub.add_response(
            "update_function_configuration", {"FunctionName": "p-h-test"}, expected
        )
        gw.update_configuration(SPEC, send_vpc=True)
        stub.assert_no_pending_responses()


@pytest.mark.parametrize(
    ("vpc_config", "subnets", "groups"),
    [
        (
            {
                "SubnetIds": ["subnet-1"],
                "SecurityGroupIds": ["sg-1"],
                "VpcId": "vpc-1",
            },
            ["subnet-1"],
            ["sg-1"],
        ),
        (None, [], []),
        ({"SubnetIds": [], "SecurityGroupIds": [], "VpcId": ""}, [], []),
    ],
    ids=["bound", "no-vpc-config", "empty-lists"],
)
def test_live_configuration_reads_vpc(gw, vpc_config, subnets, groups):
    response = {"FunctionName": "p-h-test", "Version": "$LATEST"}
    if vpc_config is not None:
        response["VpcConfig"] = vpc_config
    with Stubber(gw._fns.client) as stub:
        stub.add_response(
            "get_function",
            {"Configuration": response},
            {"FunctionName": "p-h-test"},
        )
        live = gw.get_live_configuration("p-h-test")
    assert live.subnets == subnets
    assert live.security_groups == groups


class _Recorder:
    def __init__(self):
        self.calls = []

    def wait_until_updated(self, **kwargs):
        self.calls.append(kwargs)


def test_vpc_wait_uses_the_configured_ceiling(gw):
    recorder = _Recorder()
    gw._fn = lambda _name: recorder
    gw.wait_updated("f", vpc_change=True)
    gw.wait_updated("f")
    assert recorder.calls == [{"max_attempts": 900}, {}]

    gw._vpc_wait_attempts = 5
    gw.wait_updated("f", vpc_change=True)
    assert recorder.calls[-1] == {"max_attempts": 5}


def test_vpc_wait_ceiling_comes_from_the_constructor_argument(monkeypatch):
    real = boto3.Session

    def offline(profile_name, region_name):
        return real(
            aws_access_key_id="x",
            aws_secret_access_key="x",
            region_name=region_name,
        )

    monkeypatch.setattr("boto3.Session", offline)
    gw = BotocraftGateway("p", "us-west-2", vpc_wait_attempts=7)
    assert gw._vpc_wait_attempts == 7
    assert BotocraftGateway("p", "us-west-2")._vpc_wait_attempts is None


def test_refused_binding_names_function_and_vpc(gw):
    with Stubber(gw._fns.client) as stub:
        stub.add_client_error(
            "update_function_configuration",
            "InvalidParameterValueException",
            "bad subnet",
        )
        with pytest.raises(
            ReleaseError, match="p-h-test: vpc update failed: InvalidParameterValue"
        ):
            gw.update_configuration(BOUND, send_vpc=True)


def test_refused_update_without_vpc_is_not_wrapped(gw):
    with Stubber(gw._fns.client) as stub:
        stub.add_client_error(
            "update_function_configuration",
            "InvalidParameterValueException",
            "bad subnet",
        )
        with pytest.raises(ClientError):
            gw.update_configuration(SPEC, send_vpc=False)


def _share_clients(gw):
    """Make botocraft's waiter use the stubbed client: one client per service."""
    session = gw._fns.session
    clients = {}
    real_client = session.client
    session.client = lambda name, **kw: clients.setdefault(
        name, real_client(name, **kw)
    )
    gw._fns = gw._fns.using(session)


def _stub_wait(stub, status, **reason):
    """Queue what ``wait_updated`` reads: the function, then one waiter poll."""
    stub.add_response(
        "get_function",
        {"Configuration": {"FunctionName": "p-h-test"}},
        {"FunctionName": "p-h-test"},
    )
    configuration = {"FunctionName": "p-h-test", "LastUpdateStatus": status, **reason}
    stub.add_response(
        "get_function", {"Configuration": configuration}, {"FunctionName": "p-h-test"}
    )


def test_failed_wait_reports_the_reason_code(gw):
    _share_clients(gw)
    with Stubber(gw._fns.client) as stub:
        _stub_wait(
            stub,
            "Failed",
            LastUpdateStatusReasonCode="InvalidSubnet",
            LastUpdateStatusReason="x",
        )
        with pytest.raises(
            ReleaseError, match=r"^p-h-test: vpc update failed: InvalidSubnet: x$"
        ):
            gw.wait_updated("p-h-test", vpc_change=True)
        stub.assert_no_pending_responses()


def test_timed_out_wait_names_the_function_and_the_cause(gw):
    _share_clients(gw)
    gw._vpc_wait_attempts = 1
    with Stubber(gw._fns.client) as stub:
        _stub_wait(stub, "InProgress")
        with pytest.raises(ReleaseError) as info:
            gw.wait_updated("p-h-test", vpc_change=True)
        stub.assert_no_pending_responses()
    prefix = "p-h-test: vpc update failed: "
    message = str(info.value)
    assert message.startswith(prefix)
    assert message[len(prefix) :].strip(" :")
    assert "attempts" in message
    assert isinstance(info.value.__cause__, WaiterError)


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
            "get_function",
            {"Configuration": {"FunctionName": "p-h-test"}},
            {"FunctionName": "p-h-test"},
        )
        assert gw.function_exists("p-h-test") is True
        stub.assert_no_pending_responses()


def test_function_exists_false_on_not_found(gw):
    with Stubber(gw._fns.client) as stub:
        stub.add_client_error("get_function", "ResourceNotFoundException")
        assert gw.function_exists("p-h-test") is False


def test_function_exists_reraises_other_errors(gw):
    with Stubber(gw._fns.client) as stub:
        stub.add_client_error("get_function", "AccessDeniedException")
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
