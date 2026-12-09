import pytest
from pydantic import ValidationError

from lambwright.models.config import Config, FunctionSpec, SecretSpec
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


def test_env_files_string_becomes_list():
    cfg = make(functions={"hello": {"env_files": "a.env"}})
    assert cfg.functions["hello"].env_files == ["a.env"]
    cfg = make(environments={"test": {"profile": "x", "env_files": "e.env"}})
    assert cfg.environments["test"].env_files == ["e.env"]


def test_secrets_block_lifts_default_kms_key_arn_and_accepts_bare_string():
    cfg = make(
        secrets={
            "default_kms_key_arn": "arn:k",
            "DB_PASSWORD": "${env.DB_PASSWORD}",
            "API_KEY": {"value": "${env.API_KEY}", "kms_key_arn": "arn:other"},
        }
    )
    assert cfg.secrets.default_kms_key_arn == "arn:k"
    assert set(cfg.secrets.entries) == {"DB_PASSWORD", "API_KEY"}
    assert cfg.secrets.entries["DB_PASSWORD"].value == "${env.DB_PASSWORD}"
    assert cfg.secrets.entries["DB_PASSWORD"].kms_key_arn is None
    assert cfg.secrets.entries["API_KEY"].kms_key_arn == "arn:other"


def test_secrets_default_is_empty():
    assert make().secrets.entries == {}
    assert make().functions["hello"].secrets.entries == {}


@pytest.mark.parametrize("block", [{}, {"default_kms_key_arn": "arn:k"}])
def test_secrets_block_without_entries_is_rejected(block):
    with pytest.raises(ValidationError):
        make(secrets=block)


@pytest.mark.parametrize("key", ["secrets", "env_files"])
def test_per_environment_overrides_reject_secrets_and_env_files(key):
    value = {"X": "${env.X}"} if key == "secrets" else ["a.env"]
    with pytest.raises(ValidationError):
        make(functions={"hello": {"per_environment_overrides": {"test": {key: value}}}})


@pytest.mark.parametrize("name", ["db_password", "kms_key_arn", "1ABC", "A-B"])
def test_secret_name_must_be_upper_snake(name):
    with pytest.raises(ValidationError):
        make(secrets={name: "${env.X}"})


def test_secret_value_must_be_single_env_reference():
    make(secrets={"A": "${env.X}"})
    for bad in ["literal", "a${env.X}b", "${env.X}${env.Y}", "${terraform.X}"]:
        with pytest.raises(ValidationError):
            make(secrets={"A": bad})


@pytest.mark.parametrize("bad", ["hunter2-literal", "pre-hunter2${env.X}post"])
def test_rejected_literal_value_is_not_in_the_error_message(bad):
    with pytest.raises(ValidationError) as exc:
        make(secrets={"A": bad})
    assert "hunter2" not in str(exc.value)
    assert "hunter2" not in repr([(e["loc"], e["msg"]) for e in exc.value.errors()])
    with pytest.raises(ValidationError) as exc:
        make(functions={"hello": {"secrets": {"A": {"value": bad}}}})
    assert "hunter2" not in str(exc.value)


def test_function_secrets_and_env_files_parse():
    cfg = make(
        functions={
            "hello": {
                "env_files": ["f.env"],
                "secrets": {"default_kms_key_arn": "arn:k", "TOKEN": "${env.TOKEN}"},
            }
        }
    )
    fn = cfg.functions["hello"]
    assert fn.env_files == ["f.env"]
    assert fn.secrets.default_kms_key_arn == "arn:k"
    assert "TOKEN" in fn.secrets.entries


def test_unknown_key_in_secret_entry_rejected():
    with pytest.raises(ValidationError):
        make(secrets={"A": {"value": "${env.X}", "bogus": 1}})


def test_secret_spec_is_frozen_and_function_spec_defaults_empty():
    spec = SecretSpec(
        name="A", scope="project", path="p/A", kms_key_arn="arn:k", env_key="A"
    )
    with pytest.raises(ValidationError):
        spec.name = "B"
    fs = FunctionSpec(
        name="n",
        function_name="f",
        image="i",
        command=[],
        description="",
        memory=128,
        timeout=1,
        ephemeral_storage=512,
        environment={},
    )
    assert fs.secrets == []
