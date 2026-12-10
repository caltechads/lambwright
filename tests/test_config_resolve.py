"""``${terraform.X}`` in ``resolve``."""

import pytest
import yaml

from lambwright.exc import ConfigurationError
from lambwright.models.config import Config
from lambwright.services.config_loader import resolve
from lambwright.services.env_files import EnvValues
from lambwright.services.function_settings import merge_settings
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


# --- typed placeholders, null, merge (ADR 0008) ------------------------------

#: Every output the typed-placeholder configs declare, with a default value.
OUTPUTS = {
    "mem": 512,
    "nul": None,
    "envmap": {"A": "1", "LOG_LEVEL": "INFO"},
    "portmap": {"PORT": 5432},
    "nullmap": {"A": "1", "B": None},
    "lst": ["a", "b"],
    "repo": "123.dkr.ecr/app",
    "secretmap": {"DB_PASSWORD": "plain"},
    "memlist": [128, 256],
    "listmap": {"A": ["x"], "B": "1"},
}


def typed(fn, image="reg/app:${version}", **extra):
    raw = {
        "project": "app",
        "image": image,
        "environments": ENVS,
        "functions": {"a": fn},
        "terraform": {
            "statefile": "s3://bkt/tf.tfstate",
            "lookups": {k: k for k in OUTPUTS},
        },
        **extra,
    }
    return Config.model_validate(configured(raw))


def run(cfg, env=None, **outputs):
    state = {k: {"value": v} for k, v in {**OUTPUTS, **outputs}.items()}
    lookups = TerraformLookups(cfg.terraform, FakeStateGateway(state))
    (spec,) = resolve(cfg, "test", "1.0", env, lookups)
    return spec


def test_terraform_number_fills_memory():
    assert run(typed({"memory": "${terraform.mem}"})).memory == 512


def test_terraform_null_in_base_uses_the_default():
    assert run(typed({"memory": "${terraform.nul}"})).memory == 256


def test_terraform_null_in_override_leaves_the_base():
    cfg = typed(
        {
            "memory": 1024,
            "per_environment_overrides": {"test": {"memory": "${terraform.nul}"}},
        }
    )
    assert run(cfg).memory == 1024


def test_env_text_in_memory_fails_without_the_value():
    cfg = typed({"memory": "${env.M}"})
    with pytest.raises(ConfigurationError) as exc:
        run(cfg, EnvValues({"M": "abc"}, {}))
    assert str(exc.value) == (
        "functions.a.memory: expected an integer, got text, from ${env.M}"
    )


def test_terraform_map_environment_merges_with_override():
    cfg = typed(
        {
            "environment": "${terraform.envmap}",
            "per_environment_overrides": {
                "test": {"environment": {"LOG_LEVEL": "WARNING"}}
            },
        }
    )
    assert run(cfg).environment == {"A": "1", "LOG_LEVEL": "WARNING"}


def test_literal_null_in_override_environment_removes_the_variable():
    cfg = typed(
        {
            "environment": {"A": "1", "B": "2"},
            "per_environment_overrides": {"test": {"environment": {"A": None}}},
        }
    )
    assert run(cfg).environment == {"B": "2"}


def test_override_environment_merges_key_by_key():
    cfg = typed(
        {
            "environment": {"A": "1", "B": "2"},
            "per_environment_overrides": {"test": {"environment": {"B": "3"}}},
        }
    )
    assert run(cfg).environment == {"A": "1", "B": "3"}


def test_merge_replaces_lists_and_scalars_and_merges_maps():
    base = {"memory": 256, "ids": ["a", "b"], "environment": {"A": "1", "B": "2"}}
    override = {"memory": 512, "ids": ["c"], "environment": {"A": None, "C": "3"}}
    assert merge_settings(base, override) == {
        "memory": 512,
        "ids": ["c"],
        "environment": {"B": "2", "C": "3"},
    }


def test_merge_ignores_a_none_override():
    assert merge_settings({"memory": 256}, {"memory": None}) == {"memory": 256}


def test_terraform_map_with_a_number_is_valid_environment():
    cfg = typed({"environment": "${terraform.portmap}"})
    assert run(cfg).environment == {"PORT": "5432"}


def test_terraform_map_with_a_null_value_raises_naming_the_key():
    cfg = typed({"environment": "${terraform.nullmap}"})
    with pytest.raises(ConfigurationError, match=r"nullmap.*\bB\b"):
        run(cfg)


def test_env_value_with_braces_is_kept_in_description():
    cfg = typed({"description": "${env.D}"})
    spec = run(cfg, EnvValues({"D": "Hello ${name}"}, {}))
    assert spec.description == "Hello ${name}"


def test_env_value_with_braces_fails_in_memory_without_the_value():
    cfg = typed({"memory": "${env.D}"})
    with pytest.raises(ConfigurationError) as exc:
        run(cfg, EnvValues({"D": "Hello ${name}"}, {}))
    assert str(exc.value) == (
        "functions.a.memory: expected an integer, got text, from ${env.D}"
    )


def test_secret_named_like_a_terraform_map_key_raises():
    cfg = typed(
        {"environment": "${terraform.secretmap}"},
        secrets={"default_kms_key_arn": KMS, "DB_PASSWORD": "${env.X}"},
    )
    with pytest.raises(ConfigurationError, match="DB_PASSWORD") as exc:
        run(cfg)
    assert "plain" not in str(exc.value)


def test_secret_named_like_a_letter_of_the_placeholder_does_not_clash():
    cfg = typed(
        {"environment": "${terraform.envmap}"},
        secrets={"default_kms_key_arn": KMS, "E": "${env.X}"},
    )
    spec = run(cfg)
    assert spec.environment["E"] == "ssm:/app/test/E"


def test_secret_named_like_an_override_variable_raises():
    cfg = typed(
        {"per_environment_overrides": {"test": {"environment": {"S": "x"}}}},
        secrets={"default_kms_key_arn": KMS, "S": "${env.X}"},
    )
    with pytest.raises(ConfigurationError, match=r"\bS\b.*declared as secrets"):
        run(cfg)


def test_secret_removed_variable_does_not_clash():
    cfg = typed(
        {
            "environment": {"S": "x"},
            "per_environment_overrides": {"test": {"environment": {"S": None}}},
        },
        secrets={"default_kms_key_arn": KMS, "S": "${env.X}"},
    )
    assert run(cfg).environment == {"S": "ssm:/app/test/S"}


def test_null_kms_key_arn_raises():
    cfg = typed(
        {}, secrets={"default_kms_key_arn": "${terraform.nul}", "S": "${env.X}"}
    )
    with pytest.raises(ConfigurationError, match="kms key of secret 'S'"):
        run(cfg)


def test_image_takes_a_scalar_terraform_output():
    cfg = typed({}, image="${terraform.repo}:${version}")
    assert run(cfg).image == "123.dkr.ecr/app:1.0"


def test_image_takes_env_and_lambwright_values():
    cfg = typed({}, image="reg/${lambwright.project}:${env.TAG}")
    assert run(cfg, EnvValues({"TAG": "t1"}, {})).image == "reg/app:t1"


@pytest.mark.parametrize("output", ["lst", "envmap", "nul"])
def test_image_rejects_a_list_map_or_null_output_naming_it(output):
    cfg = typed({}, image=f"reg/app:${{terraform.{output}}}")
    with pytest.raises(ConfigurationError) as exc:
        run(cfg)
    text = str(exc.value)
    assert f"${{terraform.{output}}}" in text
    assert "image" in text
    assert "123.dkr" not in text
    assert "LOG_LEVEL" not in text


def test_whole_value_list_image_is_rejected():
    cfg = typed({}, image="${terraform.lst}")
    with pytest.raises(ConfigurationError, match=r"\$\{terraform\.lst\}"):
        run(cfg)


def test_image_rejects_lambwright_function():
    cfg = typed({}, image="reg/app:${lambwright.function}")
    with pytest.raises(ConfigurationError, match=r"\$\{lambwright\.function\}"):
        run(cfg)


def test_terraform_null_value_in_override_environment_map_raises():
    cfg = typed(
        {
            "environment": {"A": "keep-me", "B": "x"},
            "per_environment_overrides": {
                "test": {"environment": {"A": "${terraform.nul}"}}
            },
        }
    )
    with pytest.raises(ConfigurationError) as exc:
        run(cfg)
    text = str(exc.value)
    assert "per_environment_overrides.test.environment.A" in text
    assert "${terraform.nul}" in text
    assert "keep-me" not in text


def test_terraform_null_value_in_base_environment_map_raises():
    cfg = typed({"environment": {"A": "${terraform.nul}", "B": "x"}})
    with pytest.raises(ConfigurationError) as exc:
        run(cfg)
    text = str(exc.value)
    assert "functions.a.environment.A" in text
    assert "${terraform.nul}" in text


def test_whole_value_terraform_null_override_environment_leaves_the_base():
    cfg = typed(
        {
            "environment": {"A": "1"},
            "per_environment_overrides": {"test": {"environment": "${terraform.nul}"}},
        }
    )
    assert run(cfg).environment == {"A": "1"}


# --- a variable whose value has the wrong shape --------------------------------

#: The end of every wrong-shape variable message.
TAKES = "a variable takes a string, number or bool"


def _shape_error(cfg):
    with pytest.raises(ConfigurationError) as exc:
        run(cfg)
    return str(exc.value)


def test_list_output_as_a_base_variable_names_the_key_not_the_override():
    cfg = typed(
        {
            "environment": {"A": "${terraform.memlist}"},
            "per_environment_overrides": {"test": {"environment": {"B": "x"}}},
        }
    )
    text = _shape_error(cfg)
    assert (
        text == f"functions.a.environment.A: ${{terraform.memlist}} is a list; {TAKES}"
    )
    assert "128" not in text


def test_list_output_as_a_base_variable_without_an_override():
    cfg = typed({"environment": {"A": "${terraform.memlist}"}})
    assert _shape_error(cfg) == (
        f"functions.a.environment.A: ${{terraform.memlist}} is a list; {TAKES}"
    )


def test_map_output_as_a_variable_value():
    cfg = typed({"environment": {"A": "${terraform.envmap}"}})
    text = _shape_error(cfg)
    assert text == f"functions.a.environment.A: ${{terraform.envmap}} is a map; {TAKES}"
    assert "INFO" not in text


def test_list_output_as_an_override_variable_names_the_override():
    cfg = typed(
        {
            "environment": {"A": "1"},
            "per_environment_overrides": {
                "test": {"environment": {"B": "${terraform.memlist}"}}
            },
        }
    )
    assert _shape_error(cfg) == (
        "functions.a.per_environment_overrides.test.environment.B: "
        f"${{terraform.memlist}} is a list; {TAKES}"
    )


def test_list_inside_a_map_output_names_the_key():
    cfg = typed({"environment": "${terraform.listmap}"})
    text = _shape_error(cfg)
    assert text == (
        f"functions.a.environment.A: ${{terraform.listmap}} has a list at A; {TAKES}"
    )
    assert "'x'" not in text


def test_list_output_through_a_yaml_merge_key_names_the_key():
    raw = yaml.safe_load(
        """
base: &base
  A: ${terraform.memlist}
fn:
  environment:
    <<: *base
"""
    )
    cfg = typed(raw["fn"])
    assert _shape_error(cfg) == (
        f"functions.a.environment.A: ${{terraform.memlist}} is a list; {TAKES}"
    )


def test_null_leaf_of_a_map_output_names_the_field():
    cfg = typed({"environment": "${terraform.nullmap}"})
    assert _shape_error(cfg) == (
        "functions.a.environment: ${terraform.nullmap} has a null value at B"
    )


def test_list_output_as_the_whole_environment_is_not_hidden_by_an_override():
    cfg = typed(
        {
            "environment": "${terraform.memlist}",
            "per_environment_overrides": {"test": {"environment": {"B": "x"}}},
        }
    )
    assert _shape_error(cfg) == (
        "functions.a.environment: ${terraform.memlist} is a list; "
        "environment takes a map"
    )
