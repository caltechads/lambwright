"""Alias reads and writes carry RevisionId."""

from __future__ import annotations

import boto3
import pytest
from botocore.stub import Stubber

from lambwright.exc import ConflictError
from lambwright.services.gateway import AliasState, BotocraftGateway
from tests.fakes import FakeGateway

ALIAS = {
    "AliasArn": "arn:aws:lambda:us-west-2:123:function:f:live",
    "Name": "live",
    "FunctionVersion": "2",
    "RevisionId": "r-read",
}


@pytest.fixture
def lambda_gw():
    from botocraft.services.lambda_ import LambdaAlias, LambdaFunction

    session = boto3.Session(
        aws_access_key_id="x", aws_secret_access_key="x", region_name="us-west-2"
    )
    g = BotocraftGateway.__new__(BotocraftGateway)
    g._fns = LambdaFunction.objects.using(session)
    g._aliases = LambdaAlias.objects.using(session)
    return g


def test_get_alias_keeps_revision_and_arn(lambda_gw):
    with Stubber(lambda_gw._aliases.client) as stub:
        stub.add_response("get_alias", ALIAS, {"FunctionName": "f", "Name": "live"})
        state = lambda_gw.get_alias("f", "live")
    assert state.version == "2"
    assert state.revision == "r-read"
    assert state.arn == ALIAS["AliasArn"]


def test_set_alias_sends_the_callers_revision_and_returns_the_new_one(lambda_gw):
    with Stubber(lambda_gw._aliases.client) as stub:
        stub.add_response("get_alias", ALIAS, {"FunctionName": "f", "Name": "live"})
        stub.add_response(
            "update_alias",
            {**ALIAS, "FunctionVersion": "3", "RevisionId": "r-next"},
            {
                "FunctionName": "f",
                "Name": "live",
                "FunctionVersion": "3",
                "RoutingConfig": {"AdditionalVersionWeights": {}},
                "RevisionId": "r0",
            },
        )
        assert lambda_gw.set_alias("f", "live", "3", revision="r0") == "r-next"


def test_empty_revision_is_not_sent(lambda_gw):
    with Stubber(lambda_gw._aliases.client) as stub:
        stub.add_response("get_alias", ALIAS, {"FunctionName": "f", "Name": "live"})
        stub.add_response(
            "update_alias",
            {**ALIAS, "FunctionVersion": "3", "RevisionId": "r-next"},
            {
                "FunctionName": "f",
                "Name": "live",
                "FunctionVersion": "3",
                "RoutingConfig": {"AdditionalVersionWeights": {}},
            },
        )
        lambda_gw.set_alias("f", "live", "3")


def test_precondition_failure_is_a_conflict(lambda_gw):
    with Stubber(lambda_gw._aliases.client) as stub:
        stub.add_response("get_alias", ALIAS, {"FunctionName": "f", "Name": "live"})
        stub.add_client_error("update_alias", "PreconditionFailedException")
        with pytest.raises(ConflictError, match="live was changed"):
            lambda_gw.set_alias("f", "live", "3", revision="r0")


def test_fake_records_a_revision_and_a_rejected_one_writes_nothing():
    gw = FakeGateway()
    gw.alias = AliasState("2", revision="r0", arn=ALIAS["AliasArn"])
    assert gw.set_alias("f", "live", "3", revision="r0") == "r1"
    assert gw.revisions == ["r0"]
    assert gw.calls == [("alias", "3", None)]
    gw.reject_revision = "r1"
    with pytest.raises(ConflictError):
        gw.set_alias("f", "live", "4", revision="r1")
    assert gw.alias.version == "3"
