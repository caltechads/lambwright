"""Preflight checks and the ECR tag lookup."""

from __future__ import annotations

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber

from lambwright.models.config import FunctionSpec
from lambwright.exc import ConfigurationError
from lambwright.services.gateway import (
    BotocraftEcrGateway,
    BotocraftGateway,
    parse_ecr_image,
)
from lambwright.services.preflight import (
    ImageTagExists,
    NoReleaseInProgress,
    Preflight,
    ShellExists,
)

SPEC = FunctionSpec(
    name="h",
    function_name="p-test-h",
    image="r/p:1.0.0",
    command=["p.functions.h.handler"],
    description="d",
    memory=256,
    timeout=30,
    ephemeral_storage=512,
    environment={},
)


class FakeLambda:
    def __init__(self, exists=True, status="Successful"):
        self.exists = exists
        self.status = status

    def function_exists(self, n):
        return self.exists

    def update_status(self, n):
        if not self.exists:
            raise LookupError(n)
        return self.status


class FakeEcr:
    def __init__(self, present=True):
        self.present = present
        self.seen = []

    def tag_exists(self, image):
        self.seen.append(image)
        return self.present


def test_all_checks_pass():
    checks = [
        ShellExists(FakeLambda()),
        ImageTagExists(FakeEcr()),
        NoReleaseInProgress(FakeLambda()),
    ]
    assert Preflight(checks).run(SPEC) == []


def test_each_check_reports_an_error():
    pf = Preflight(
        [
            ShellExists(FakeLambda(exists=False)),
            ImageTagExists(FakeEcr(present=False)),
            NoReleaseInProgress(FakeLambda(status="InProgress")),
        ]
    )
    problems = pf.run(SPEC)
    assert [p.level for p in problems] == ["error", "error", "error"]
    assert "p-test-h" in problems[0].message
    assert "r/p:1.0.0" in problems[1].message
    assert "in progress" in problems[2].message


@pytest.mark.parametrize("status", [None, "Successful", "Failed"])
def test_not_in_progress(status):
    assert NoReleaseInProgress(FakeLambda(status=status)).check(SPEC) == []


def test_in_progress_check_skips_missing_shell():
    assert NoReleaseInProgress(FakeLambda(exists=False)).check(SPEC) == []


@pytest.fixture
def session():
    return boto3.Session(
        aws_access_key_id="x",
        aws_secret_access_key="x",
        region_name="us-west-2",  # noqa: S106
    )


@pytest.fixture
def ecr(session):
    from botocraft.services.ecr import ECRImage

    g = BotocraftEcrGateway.__new__(BotocraftEcrGateway)
    g._images = ECRImage.objects.using(session)
    return g


IMG = "123456789012.dkr.ecr.us-west-2.amazonaws.com/r/p:1.0.0"


def _args(repo="r/p", tag="1.0.0"):
    return {
        "repositoryName": repo,
        "imageIds": [{"imageTag": tag}],
        "acceptedMediaTypes": ["application/vnd.docker.distribution.manifest.v2+json"],
    }


def test_tag_exists_true(ecr):
    image = {
        "registryId": "123456789012",
        "repositoryName": "r/p",
        "imageId": {"imageTag": "1.0.0", "imageDigest": "sha256:" + "a" * 64},
        "imageManifest": "{}",
    }
    with Stubber(ecr._images.client) as stub:
        stub.add_response(
            "batch_get_image", {"images": [image], "failures": []}, _args()
        )
        assert ecr.tag_exists(IMG) is True


def test_tag_exists_false_on_failures(ecr):
    failure = {
        "imageId": {"imageTag": "1.0.0"},
        "failureCode": "ImageNotFound",
        "failureReason": "Requested image not found",
    }
    with Stubber(ecr._images.client) as stub:
        stub.add_response(
            "batch_get_image", {"images": [], "failures": [failure]}, _args()
        )
        assert ecr.tag_exists(IMG) is False


def test_tag_exists_sends_repository_with_slashes_and_tag(ecr):
    with Stubber(ecr._images.client) as stub:
        stub.add_response("batch_get_image", {"images": [], "failures": []}, _args())
        ecr.tag_exists(IMG)


def test_tag_exists_reraises_other_errors(ecr):
    with Stubber(ecr._images.client) as stub:
        stub.add_client_error("batch_get_image", "AccessDeniedException")
        with pytest.raises(ClientError):
            ecr.tag_exists(IMG)


def test_update_status_reads_last_update_status(session):
    from botocraft.services.lambda_ import LambdaFunction

    g = BotocraftGateway.__new__(BotocraftGateway)
    g._fns = LambdaFunction.objects.using(session)
    cfg = {"FunctionName": "p-test-h", "LastUpdateStatus": "InProgress"}
    with Stubber(g._fns.client) as stub:
        stub.add_response(
            "get_function_configuration",
            cfg,
            {"FunctionName": "p-test-h"},
        )
        assert g.update_status("p-test-h") == "InProgress"


def test_parse_ecr_image_accepts_slashed_repository():
    host = "123456789012.dkr.ecr.us-west-2.amazonaws.com"
    assert parse_ecr_image(f"{host}/org/app:1.2.3") == (
        "123456789012",
        "org/app",
        "1.2.3",
    )


@pytest.mark.parametrize(
    "image",
    [
        "123456789012.dkr.ecr.us-west-2.amazonaws.com/app",  # untagged
        "123456789012.dkr.ecr.us-west-2.amazonaws.com/app@sha256:" + "a" * 64,
        "123456789012.dkr.ecr.us-west-2.amazonaws.com/:1.0",  # no repository
        "localhost:5000/app:1.0",
        "my.org/app:1.0",
        "r/p:1.0.0",
        "app",
    ],
)
def test_parse_ecr_image_rejects(image):
    with pytest.raises(ConfigurationError, match="not a tagged ECR image"):
        parse_ecr_image(image)


def test_bad_reference_becomes_a_problem_not_a_crash():
    problems = ImageTagExists(BotocraftEcrGateway.__new__(BotocraftEcrGateway)).check(
        SPEC
    )
    assert [p.level for p in problems] == ["error"]
    assert "r/p:1.0.0" in problems[0].message
