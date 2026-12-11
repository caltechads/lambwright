import pytest
from pydantic import ValidationError

from lambwright.models.config import Config, FunctionSpec, SecretSpec
from lambwright.services.config_loader import resolve
from tests.fakes import configured

BASE = {
    "project": "p",
    "image": "r/p:${lambwright.version}",
    "environments": {"test": {"profile": "x"}, "prod": {"profile": "y"}},
    "functions": {"hello": {}},
}


def make(**extra):
    return Config.model_validate(configured({**BASE, **extra}))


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
        function_name="p-a-test",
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
    assert "p-a-test" in text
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


#: A distinctive marker that a rejected entry must never echo back.
LEAK_MARK = "ZQXMARK-9f3c"
#: A distinctive non-string value.
LEAK_INT = 987654321

#: Secret entries of the wrong type, each carrying a marker.
BAD_TYPED = {
    "entry-kms-list": {
        "secrets": {
            "default_kms_key_arn": "arn:k",
            "A": {"value": "${env.X}", "kms_key_arn": [LEAK_MARK]},
        }
    },
    "entry-kms-dict": {
        "secrets": {
            "default_kms_key_arn": "arn:k",
            "A": {"value": "${env.X}", "kms_key_arn": {"k": LEAK_MARK}},
        }
    },
    "project-default-kms-list": {
        "secrets": {"default_kms_key_arn": [LEAK_MARK], "A": "${env.X}"}
    },
    "function-default-kms-dict": {
        "functions": {
            "hello": {
                "secrets": {"default_kms_key_arn": {"k": LEAK_MARK}, "A": "${env.X}"}
            }
        }
    },
    "value-list": {
        "secrets": {"default_kms_key_arn": "arn:k", "A": {"value": [LEAK_MARK]}}
    },
    "value-dict": {
        "secrets": {"default_kms_key_arn": "arn:k", "A": {"value": {"k": LEAK_MARK}}}
    },
    "bare-value-list": {"secrets": {"default_kms_key_arn": "arn:k", "A": [LEAK_MARK]}},
    "value-int": {
        "secrets": {"default_kms_key_arn": "arn:k", "A": {"value": LEAK_INT}}
    },
    "function-value-dict": {
        "functions": {
            "hello": {
                "secrets": {
                    "default_kms_key_arn": "arn:k",
                    "A": {"value": {"k": LEAK_MARK}},
                }
            }
        }
    },
}


@pytest.mark.parametrize("extra", list(BAD_TYPED.values()), ids=list(BAD_TYPED))
def test_rejected_non_string_kms_key_or_value_is_not_in_the_error_message(extra):
    with pytest.raises(ValidationError) as exc:
        make(**extra)
    errors = exc.value.errors()
    # Control: the marker did reach the rejected field, so its absence below counts.
    assert any(
        LEAK_MARK in repr(e.get("input")) or str(LEAK_INT) in repr(e.get("input"))
        for e in errors
    )
    for text in (str(exc.value), repr([(e["loc"], e["msg"]) for e in errors])):
        assert LEAK_MARK not in text
        assert str(LEAK_INT) not in text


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


def test_package_is_no_longer_a_config_key():
    with pytest.raises(ValidationError, match="package"):
        Config.model_validate({**BASE, "package": "p"})


def test_function_without_a_handler_is_rejected_naming_the_field():
    raw = {**BASE, "functions": {"hello": {}}}
    with pytest.raises(ValidationError, match=r"functions\.hello\.handler"):
        Config.model_validate(raw)


def test_empty_handler_is_rejected():
    raw = {**BASE, "functions": {"hello": {"handler": ""}}}
    with pytest.raises(ValidationError, match="handler"):
        Config.model_validate(raw)


def test_a_per_environment_override_may_still_change_the_handler():
    raw = {
        **BASE,
        "functions": {
            "hello": {
                "handler": "myapp.a.handler",
                "per_environment_overrides": {"prod": {"handler": "myapp.b.handler"}},
            }
        },
    }
    cfg = Config.model_validate(raw)
    (spec,) = resolve(cfg, "prod", "1.0.0")
    assert spec.command == ["myapp.b.handler"]
    (spec,) = resolve(cfg, "test", "1.0.0")
    assert spec.command == ["myapp.a.handler"]


def test_the_command_is_the_functions_handler_as_written():
    raw = {**BASE, "functions": {"hello": {"handler": "other_pkg.sub.mod.entry"}}}
    (spec,) = resolve(Config.model_validate(raw), "test", "1.0.0")
    assert spec.command == ["other_pkg.sub.mod.entry"]


# --- placeholders refused where a literal is needed before the state is read ---

REASON = "needed before the Terraform state can be read"
TF = "${terraform.x}"
TF_SECRET = "SUPER-TAIL"


def _refused(path, **extra):
    extra_cfg = dict(extra)
    base = {**BASE, **extra_cfg.pop("_base", {})}
    cfg = configured({**base, **extra_cfg})
    with pytest.raises(ValidationError) as exc:
        Config.model_validate(cfg)
    text = str(exc.value)
    assert path in text
    assert REASON in text
    assert TF_SECRET not in text
    return text


def test_terraform_placeholder_in_project_is_refused():
    with pytest.raises(ValidationError) as exc:
        Config.model_validate(
            configured({**BASE, "project": "p-${terraform.x}-" + TF_SECRET})
        )
    assert "project" in str(exc.value)
    assert REASON in str(exc.value)
    assert TF_SECRET not in str(exc.value)


@pytest.mark.parametrize("field", ["profile", "region"])
def test_terraform_placeholder_in_environment_profile_region_is_refused(field):
    envs = {"prod": {"profile": "y", field: "${terraform.x}" + TF_SECRET}}
    _refused(f"environments.prod.{field}", environments=envs)


def test_environment_env_files_refuse_env_and_terraform():
    for bad in ("${env.HOME}" + TF_SECRET, "${terraform.x}" + TF_SECRET):
        envs = {"prod": {"profile": "y", "env_files": ["ok", bad]}}
        _refused("environments.prod.env_files[1]", environments=envs)


def test_function_env_files_refuse_env_and_terraform():
    fns = {"hello": {"env_files": ["${env.HOME}" + TF_SECRET]}}
    _refused("functions.hello.env_files[0]", functions=fns)


def test_env_files_still_allow_lambwright_environment():
    envs = {"prod": {"profile": "y", "env_files": ["${lambwright.environment}.env"]}}
    fns = {"hello": {"env_files": ["${lambwright.environment}.env"]}}
    make(environments=envs, functions=fns)


@pytest.mark.parametrize("field", ["profile", "region"])
def test_terraform_block_profile_region_refuse_terraform(field):
    tf = {"statefile": "s3://b/k", field: "${terraform.x}" + TF_SECRET}
    _refused(f"terraform.{field}", terraform=tf)


@pytest.mark.parametrize("bad", ["${env.A}", "${terraform.x}"])
def test_statefile_refuses_env_and_terraform(bad):
    _refused("terraform.statefile", terraform={"statefile": f"s3://b/{bad}{TF_SECRET}"})


def test_statefile_still_allows_lambwright_environment():
    make(terraform={"statefile": "s3://b/${lambwright.environment}/k"})


def test_secret_name_with_placeholder_is_refused():
    _refused("secrets", secrets={"${env.X}": "${env.Y}"})


def test_function_secret_name_with_placeholder_is_refused():
    fns = {"hello": {"secrets": {"A_${env.X}": "${env.Y}"}}}
    _refused("functions.hello.secrets", functions=fns)


def test_mapping_keys_with_placeholders_are_refused():
    _refused("environment", functions={"hello": {"environment": {"A_${env.X}": "v"}}})
    with pytest.raises(ValidationError, match=r"terraform\.lookups"):
        make(terraform={"statefile": "s3://b/k", "lookups": {"a_${env.X}": "o"}})
    _refused("environments", environments={"${env.X}": {"profile": "y"}})
    _refused("functions", functions={"${env.X}": {}})


def test_terraform_placeholder_still_allowed_in_secret_kms_keys():
    make(
        terraform={"statefile": "s3://b/k", "lookups": {"k": "o"}},
        secrets={
            "default_kms_key_arn": "${terraform.k}",
            "A": {"value": "${env.A}", "kms_key_arn": "${terraform.k}"},
        },
    )


def _fn(**fields):
    return make(functions={"hello": fields}).functions["hello"]


def test_typed_function_settings_accept_a_placeholder():
    assert _fn(memory="${terraform.mem}").memory == "${terraform.mem}"


@pytest.mark.parametrize(
    "fields",
    [{"memory": 99999}, {"memory": None}, {"timeout": None}, {"handler": None},
     {"ephemeral_storage": None}, {"environment": None}, {"memory": "plain"}],
)  # fmt: skip
def test_typed_function_settings_still_reject_bad_literals(fields):
    with pytest.raises(ValidationError):
        make(functions={"hello": fields})


def test_description_and_override_fields_accept_null():
    fn = _fn(description=None, per_environment_overrides={"prod": {"memory": None}})
    assert fn.description is None
    assert fn.per_environment_overrides["prod"].memory is None


def test_override_environment_value_may_be_null():
    fn = _fn(per_environment_overrides={"prod": {"environment": {"A": None}}})
    assert fn.per_environment_overrides["prod"].environment == {"A": None}


def test_override_validation_error_does_not_echo_the_input():
    from lambwright.models.functions import FunctionOverride

    with pytest.raises(ValidationError) as err:
        FunctionOverride.model_validate({"memory": "SECRET-LITERAL"})
    assert "SECRET" not in str(err.value)
