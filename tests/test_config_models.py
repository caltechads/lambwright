import pytest
from pydantic import ValidationError

from lambwright.models.config import Config
from lambwright.services.config_loader import resolve

BASE = {
    "project": "p",
    "package": "p",
    "image": "r/p:${lambwright.version}",
    "environments": {"test": {"profile": "x"}, "prod": {"profile": "y"}},
    "functions": {"hello": {}},
}


def make(**extra):
    return Config.model_validate({**BASE, **extra})


def test_terraform_block_parses_the_example():
    cfg = make(
        terraform={
            "statefile": "s3://bucket/env:/${lambwright.environment}/myapp/app",
            "profile": "sso",
            "region": "us-west-2",
            "lookups": {"ecr_repo_url": "ecr_repository_url"},
        }
    )
    assert cfg.terraform.lookups == {"ecr_repo_url": "ecr_repository_url"}
    assert cfg.terraform.profile == "sso"


@pytest.mark.parametrize(
    "url", ["bucket/key", "s3://bucket", "s3://bucket/", "s3:///key", "http://b/k"]
)
def test_statefile_must_be_s3_url_with_key(url):
    with pytest.raises(ValidationError):
        make(terraform={"statefile": url})


def test_lookup_name_must_not_contain_dots():
    with pytest.raises(ValidationError):
        make(terraform={"statefile": "s3://b/k", "lookups": {"a.b": "out"}})


def test_unknown_key_in_terraform_block_rejected():
    with pytest.raises(ValidationError):
        make(terraform={"statefile": "s3://b/k", "bogus": 1})


def test_config_without_terraform_still_valid():
    assert make().terraform is None


def test_per_environment_overrides_apply_for_that_environment_only():
    cfg = make(
        functions={"hello": {"per_environment_overrides": {"prod": {"memory": 512}}}}
    )
    (t,) = resolve(cfg, "test", "1.0.0")
    (p,) = resolve(cfg, "prod", "1.0.0")
    assert (t.memory, p.memory) == (256, 512)


def test_old_environments_key_under_a_function_is_rejected():
    with pytest.raises(ValidationError):
        make(functions={"hello": {"environments": {"prod": {"memory": 512}}}})


@pytest.mark.parametrize("key", ["env_files", "secrets"])
def test_override_rejects_env_files_and_secrets(key):
    with pytest.raises(ValidationError):
        make(functions={"hello": {"per_environment_overrides": {"prod": {key: []}}}})


def test_function_spec_repr_hides_image_and_environment():
    from lambwright.models.config import FunctionSpec

    spec = FunctionSpec(
        name="a",
        function_name="p-test-a",
        image="reg/app:SENTINEL-image",
        command=["h"],
        description="d",
        memory=128,
        timeout=3,
        ephemeral_storage=512,
        environment={"K": "SENTINEL-env"},
    )
    text = repr(spec)
    assert "SENTINEL" not in text
    assert "p-test-a" in text
    assert spec.image == "reg/app:SENTINEL-image"
