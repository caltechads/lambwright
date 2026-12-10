"""``${terraform.X}`` in ``resolve``."""

import pytest

from lambwright.exc import ConfigurationError
from lambwright.models.config import Config
from lambwright.services.config_loader import resolve
from lambwright.services.env_files import EnvValues
from lambwright.services.lookups import TerraformLookups
from tests.fakes import FakeStateGateway, configured

ENVS = {"test": {"profile": "p", "region": "us-east-1"}}


def make(image="reg/app:${version}", terraform=True, env=None, **extra):
    raw = {
        "project": "app",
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
    return Config.model_validate(configured(raw))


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
    (spec,) = resolve(cfg, "test", "1.0", EnvValues({"TOKEN": "x"}, {}))
    assert spec.environment == {"T": "x", "E": "test", "V": "1.0"}
    assert spec.image == "reg/app:1.0"


# --- secrets and EnvValues ---------------------------------------------------


KMS = "arn:aws:kms:us-west-2:1:key/k"


def with_secrets(**extra):
    cfg = make(terraform=False, **extra)
    return cfg


def test_resolve_injects_each_secret_under_its_last_path_part():
    cfg = with_secrets(secrets={"default_kms_key_arn": KMS, "DB_PASSWORD": "${env.PW}"})
    (spec,) = resolve(cfg, "test", "1.0")
    assert spec.environment["DB_PASSWORD"] == "ssm:/app/test/DB_PASSWORD"
    assert [s.path for s in spec.secrets] == ["/app/test/DB_PASSWORD"]
    # The Function never names it under environment:.
    assert "DB_PASSWORD" not in cfg.functions["a"].environment


def test_resolve_function_secret_wins_over_project_secret_in_environment():
    cfg = make(
        terraform=False,
        secrets={"default_kms_key_arn": KMS, "T": "${env.P}"},
    )
    cfg.functions["a"].secrets = (
        Config.model_validate(
            configured(
                {
                    "project": "x",
                    "image": "i:1",
                    "environments": ENVS,
                    "functions": {"a": {"secrets": {"T": "${env.F}"}}},
                }
            )
        )
        .functions["a"]
        .secrets
    )
    (spec,) = resolve(cfg, "test", "1.0")
    assert spec.environment["T"] == "ssm:/app/test/a/T"
    assert [s.scope for s in spec.secrets] == ["function"]


def test_resolve_does_not_expose_env_value_in_spec():
    cfg = with_secrets(secrets={"default_kms_key_arn": KMS, "TOKEN": "${env.TK}"})
    env = EnvValues(values={"TK": "hunter2-value"}, origin={"TK": "f"})
    (spec,) = resolve(cfg, "test", "1.0", env)
    assert "hunter2-value" not in spec.model_dump_json()
    assert spec.secrets[0].env_key == "TK"
    assert "value" not in type(spec.secrets[0]).model_fields


def test_resolve_fills_env_from_env_values():
    cfg = make(terraform=False, env={"T": "${env.TOKEN}"})
    env = EnvValues(values={"TOKEN": "x"}, origin={})
    (spec,) = resolve(cfg, "test", "1.0", env)
    assert spec.environment == {"T": "x"}


def test_resolve_has_no_env_file_keyword():
    cfg = make(terraform=False)
    with pytest.raises(TypeError):
        resolve(cfg, "test", "1.0", env_file={})  # type: ignore[call-arg]


class _PerFunction:
    """An Env source with a different value per Function."""

    def __init__(self):
        self.asked = []

    def for_function(self, name):
        self.asked.append(name)
        return EnvValues({"TOKEN": f"for-{name}"}, {})


def test_resolve_asks_the_env_source_per_function():
    cfg = make(terraform=False, env={"T": "${env.TOKEN}"})
    source = _PerFunction()
    (spec,) = resolve(cfg, "test", "1.0", source)
    assert spec.environment == {"T": "for-a"}
    assert source.asked == ["a"]  # the image has no ${env.X}: no Environment layer


def test_resolve_fills_the_image_from_the_environment_layer():
    cfg = make(image="reg/app:${env.TOKEN}", terraform=False)
    (spec,) = resolve(cfg, "test", "1.0", _PerFunction())
    assert spec.image == "reg/app:for-None"


def test_resolve_missing_lookup_raises():
    cfg = make(
        secrets={"default_kms_key_arn": "${terraform.nope}", "A": "${env.A}"},
    )
    lookups, _ = lk(cfg)
    with pytest.raises(ConfigurationError, match="nope"):
        resolve(cfg, "test", "1.0", lookups=lookups)


def test_resolve_replaces_terraform_in_key_arn_via_lookups():
    cfg = make(secrets={"default_kms_key_arn": "${terraform.repo}", "A": "${env.A}"})
    lookups, gw = lk(cfg)
    (spec,) = resolve(cfg, "test", "1.0", lookups=lookups)
    assert spec.secrets[0].kms_key_arn == "123.dkr.ecr/app"
    assert len(gw.calls) == 1


def test_settings_has_no_secrets_key():
    cfg = with_secrets(secrets={"default_kms_key_arn": KMS, "A": "${env.A}"})
    (spec,) = resolve(cfg, "test", "1.0")
    assert "secrets" not in spec.settings()


def test_resolve_replaces_version_in_key_arn():
    cfg = with_secrets(
        secrets={"default_kms_key_arn": "k/${lambwright.version}", "A": "${env.A}"}
    )
    (spec,) = resolve(cfg, "test", "1.0")
    assert spec.secrets[0].kms_key_arn == "k/1.0"


def test_function_name_is_project_function_environment():
    from lambwright.services.config_loader import function_name

    assert function_name("myapp", "test", "hello") == "myapp-hello-test"
