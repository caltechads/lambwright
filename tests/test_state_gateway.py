"""BotocraftStateGateway: S3 and credential failures map to a kind."""

import io

import boto3
import pytest
from botocore.exceptions import (
    ClientError,
    NoCredentialsError,
    UnauthorizedSSOTokenError,
)
from botocore.response import StreamingBody
from botocraft.services.s3 import S3Object

from lambwright.exc import StateAccessError
from lambwright.services.gateway import BotocraftStateGateway

FAKE_KEY = "AKIAABCDEFGHIJKLMNOP"


def _client_error(code, message="boom"):
    return ClientError({"Error": {"Code": code, "Message": message}}, "GetObject")


def _fail_with(monkeypatch, exc):
    def contents(self, *_a, **_k):
        raise exc

    monkeypatch.setattr(S3Object, "contents", contents)
    monkeypatch.setattr("boto3.Session", lambda **_k: object())
    monkeypatch.setattr(S3Object, "set_session", lambda self, _s: None)


def _read():
    return BotocraftStateGateway().read("bkt", "k", "p", None)


def test_read_returns_body(monkeypatch):
    raw = b'{"outputs": {}}'

    class Resp:
        Body = StreamingBody(io.BytesIO(raw), len(raw))

    monkeypatch.setattr(S3Object, "contents", lambda self, *_a, **_k: Resp)
    monkeypatch.setattr("boto3.Session", lambda **_k: object())
    monkeypatch.setattr(S3Object, "set_session", lambda self, _s: None)
    assert _read() == raw


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (NoCredentialsError(), "no_credentials"),
        (_client_error("ExpiredToken"), "expired"),
        (_client_error("ExpiredTokenException"), "expired"),
        (UnauthorizedSSOTokenError(), "sso_expired"),
        (_client_error("NoSuchBucket"), "no_bucket"),
        (_client_error("AccessDenied"), "no_key_or_denied"),
        (_client_error("NoSuchKey"), "no_key_or_denied"),
        (_client_error("SlowDown", "slow down"), "other"),
    ],
)
def test_error_maps_to_kind(monkeypatch, exc, kind):
    _fail_with(monkeypatch, exc)
    with pytest.raises(StateAccessError) as err:
        _read()
    assert err.value.kind == kind


def test_other_keeps_aws_text(monkeypatch):
    _fail_with(monkeypatch, _client_error("SlowDown", "please slow down"))
    with pytest.raises(StateAccessError) as err:
        _read()
    assert "please slow down" in err.value.detail


def test_key_in_error_text_never_reaches_detail(monkeypatch):
    _fail_with(monkeypatch, _client_error("Weird", f"bad key {FAKE_KEY} here"))
    with pytest.raises(StateAccessError) as err:
        _read()
    assert FAKE_KEY not in str(err.value)
    assert FAKE_KEY not in err.value.detail


def test_unconfigured_profile_is_mapped(monkeypatch, tmp_path):
    cfg = tmp_path / "config"
    cfg.write_text("[default]\nregion = us-east-1\n")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(cfg))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "none"))
    with pytest.raises(StateAccessError) as err:
        BotocraftStateGateway().read("bkt", "k", "nope", None)
    assert err.value.kind == "no_profile"
    assert boto3  # real Session was used
