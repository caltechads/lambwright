"""``${terraform.X}`` in ``resolve``."""

import pytest

from lambwright.exc import ConfigurationError
from lambwright.models.config import Config
from lambwright.services.config_loader import resolve
from lambwright.services.lookups import TerraformLookups
from tests.fakes import FakeStateGateway

ENVS = {"test": {"profile": "p", "region": "us-east-1"}}


def make(image="reg/app:${version}", terraform=True, env=None, **extra):
    raw = {
        "project": "app",
        "package": "app",
        "image": image,
        "environments": ENVS,
        "functions": {"a": {"environment": env or {}}},
        **extra,
    }
    if terraform:
        raw["terraform"] = {
            "statefile": "s3://bkt/${lambwright.environment}/tf.tfstate",
            "lookups": {"repo": "repo_url", "tok": "token"},
        }
    return Config.model_validate(raw)


def lk(cfg, gw=None):
    gw = gw or FakeStateGateway(
        {
            "repo_url": {"value": "123.dkr.ecr/app"},
            "token": {"value": "s3cr3t-value", "sensitive": True},
        }
    )
    return TerraformLookups(cfg.terraform, gw), gw


def test_image_uses_lookup():
    cfg = make(image="${terraform.repo}:${version}")
    lookups, gw = lk(cfg)
    (spec,) = resolve(cfg, "test", "1.0", lookups=lookups)
    assert spec.image == "123.dkr.ecr/app:1.0"
    assert gw.calls == [("bkt", "test/tf.tfstate", None, None)]


def test_lookup_in_function_environment():
    cfg = make(env={"REPO": "${terraform.repo}"})
    lookups, gw = lk(cfg)
    (spec,) = resolve(cfg, "test", "1.0", lookups=lookups)
    assert spec.environment == {"REPO": "123.dkr.ecr/app"}
    assert len(gw.calls) == 1


def test_no_lookup_placeholder_means_no_state_read():
    cfg = make()
    lookups, gw = lk(cfg)
    resolve(cfg, "test", "1.0", lookups=lookups)
    assert gw.calls == []


def test_lookup_without_terraform_block_errors():
    cfg = make(image="${terraform.repo}:1", terraform=False)
    with pytest.raises(ConfigurationError, match="no terraform block declared"):
        resolve(cfg, "test", "1.0")


def test_lookup_namespace_is_rejected_naming_terraform():
    cfg = make(image="${lookup.repo}:1")
    with pytest.raises(ConfigurationError, match=r"\$\{terraform\.repo\}"):
        resolve(cfg, "test", "1.0")


def test_sensitive_lookup_not_in_error_text():
    cfg = make(image="reg/${terraform.tok}")
    lookups, _ = lk(cfg)
    with pytest.raises(ConfigurationError) as exc:
        resolve(cfg, "test", "1.0", lookups=lookups)
    assert "s3cr3t-value" not in str(exc.value)


def test_existing_env_and_version_placeholders_unchanged():
    cfg = make(
        image="reg/app:${version}",
        terraform=False,
        env={"T": "${env.TOKEN}", "E": "${environment}", "V": "${version}"},
    )
    (spec,) = resolve(cfg, "test", "1.0", {"TOKEN": "x"})
    assert spec.environment == {"T": "x", "E": "test", "V": "1.0"}
    assert spec.image == "reg/app:1.0"
