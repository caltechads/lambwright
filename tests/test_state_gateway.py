"""BotocraftStateGateway against a botocore Stubber."""

import io

import boto3
from botocore.response import StreamingBody
from botocore.stub import Stubber

from lambwright.services.gateway import BotocraftStateGateway


def test_get_object_receives_bucket_and_key(monkeypatch):
    client = boto3.Session(
        aws_access_key_id="a", aws_secret_access_key="b", region_name="us-east-1"
    ).client("s3")
    session = boto3.Session()
    monkeypatch.setattr(session, "client", lambda *_a, **_k: client)
    monkeypatch.setattr("boto3.Session", lambda **_k: session)
    raw = b'{"outputs": {}}'
    with Stubber(client) as stub:
        stub.add_response(
            "get_object",
            {"Body": StreamingBody(io.BytesIO(raw), len(raw))},
            {"Bucket": "bkt", "Key": "prod/tf.tfstate"},
        )
        assert BotocraftStateGateway().read("bkt", "prod/tf.tfstate", None, None) == raw
        stub.assert_no_pending_responses()
