"""Secret paths, KMS key precedence and errors."""

import pytest

from lambwright.exc import ConfigurationError
from lambwright.models.config import Config, SecretsBlock
from lambwright.services.secret_declarations import SecretDeclarations
from tests.fakes import configured

KEY_P = "arn:aws:kms:us-west-2:1:key/project"
KEY_F = "arn:aws:kms:us-west-2:1:key/function"
KEY_S = "arn:aws:kms:us-west-2:1:key/secret"


class FakeReader:
    """Answers ``${terraform.X}`` with ``<X>``."""

    def get(self, name: str) -> str:
        return f"arn-of-{name}"

    def redact(self, text: str) -> str:
        return text


def make(secrets=None, functions=None, environments=None):
    raw = {
        "project": "myapp",
        "image": "reg/app:${version}",
        "environments": environments or {"test": {"profile": "p"}},
        "functions": functions or {"a": {}},
    }
    if secrets is not None:
        raw["secrets"] = secrets
    return Config.model_validate(configured(raw))


def declared(cfg, function="a", environment="test"):
    return SecretDeclarations(cfg, environment, "2.0", FakeReader()).for_function(
        function
    )


def test_project_secret_path():
    cfg = make({"default_kms_key_arn": KEY_P, "DB_PASSWORD": "${env.DB_PW}"})
    (spec,) = declared(cfg)
    assert spec.path == "/myapp/test/DB_PASSWORD"
    assert spec.scope == "project"
    assert spec.name == "DB_PASSWORD"
    assert spec.env_key == "DB_PW"
    assert spec.kms_key_arn == KEY_P


def test_function_secret_path_has_function_segment():
    cfg = make(
        functions={
            "a": {"secrets": {"default_kms_key_arn": KEY_F, "TOKEN": "${env.TOKEN}"}}
        }
    )
    (spec,) = declared(cfg)
    assert spec.path == "/myapp/test/a/TOKEN"
    assert spec.scope == "function"


def test_function_secret_wins_over_project_secret_of_same_name():
    cfg = make(
        {"default_kms_key_arn": KEY_P, "TOKEN": "${env.PROJECT_TOKEN}"},
        functions={
            "a": {
                "secrets": {"default_kms_key_arn": KEY_F, "TOKEN": "${env.OWN_TOKEN}"}
            }
        },
    )
    (spec,) = declared(cfg)
    assert (spec.scope, spec.env_key) == ("function", "OWN_TOKEN")


def test_key_precedence_secret_then_function_then_project():
    cfg = make(
        {"default_kms_key_arn": KEY_P, "P": "${env.P}"},
        functions={
            "a": {
                "secrets": {
                    "default_kms_key_arn": KEY_F,
                    "OWN": {"value": "${env.OWN}", "kms_key_arn": KEY_S},
                    "DEFAULTED": "${env.D}",
                }
            },
            "b": {"secrets": {"INHERITS": "${env.I}"}},
        },
    )
    by_name = {s.name: s for s in declared(cfg, "a")}
    assert by_name["OWN"].kms_key_arn == KEY_S
    assert by_name["DEFAULTED"].kms_key_arn == KEY_F
    assert by_name["P"].kms_key_arn == KEY_P
    assert {s.name: s.kms_key_arn for s in declared(cfg, "b")}["INHERITS"] == KEY_P


def test_terraform_placeholder_in_key_is_replaced():
    cfg = make(
        {
            "default_kms_key_arn": "${terraform.kms}/${lambwright.environment}",
            "A": "${env.A}",
        }
    )
    (spec,) = declared(cfg)
    assert spec.kms_key_arn == "arn-of-kms/test"


def test_lambwright_function_in_key_is_replaced():
    cfg = make(
        functions={
            "a": {
                "secrets": {
                    "default_kms_key_arn": "k/${lambwright.function}",
                    "A": "${env.A}",
                }
            }
        }
    )
    assert declared(cfg)[0].kms_key_arn == "k/a"


def test_missing_project_default_kms_key_arn_stops():
    cfg = make({"A": "${env.A}"})
    with pytest.raises(ConfigurationError, match="default_kms_key_arn") as exc:
        declared(cfg)
    assert "secrets" in str(exc.value)


def test_function_section_without_any_default_stops():
    cfg = make(functions={"a": {"secrets": {"A": "${env.A}"}}})
    with pytest.raises(ConfigurationError, match=r"functions\.a\.secrets"):
        declared(cfg)


def test_function_section_inherits_project_default():
    cfg = make(
        {"default_kms_key_arn": KEY_P, "P": "${env.P}"},
        functions={"a": {"secrets": {"A": "${env.A}"}}},
    )
    assert {s.name: s.kms_key_arn for s in declared(cfg)} == {"A": KEY_P, "P": KEY_P}


def test_secrets_section_with_no_secrets_stops():
    cfg = make()
    cfg.secrets = SecretsBlock.model_construct(default_kms_key_arn=KEY_P, entries={})
    with pytest.raises(ConfigurationError, match="no secrets"):
        declared(cfg)


def test_environment_variable_named_like_a_secret_stops():
    cfg = make(
        {"default_kms_key_arn": KEY_P, "DB_PASSWORD": "${env.X}"},
        functions={"a": {"environment": {"DB_PASSWORD": "plain"}}},
    )
    with pytest.raises(ConfigurationError, match="DB_PASSWORD") as exc:
        declared(cfg)
    assert "plain" not in str(exc.value)


def test_environment_variable_named_like_a_secret_in_override_stops():
    cfg = make(
        {"default_kms_key_arn": KEY_P, "DB_PASSWORD": "${env.X}"},
        functions={
            "a": {
                "per_environment_overrides": {
                    "test": {"environment": {"DB_PASSWORD": "plain"}}
                }
            }
        },
    )
    with pytest.raises(ConfigurationError, match="DB_PASSWORD"):
        declared(cfg)


def test_config_without_any_secrets_section_is_valid():
    assert declared(make()) == []


def test_two_functions_get_distinct_paths_for_same_key():
    cfg = make(
        functions={
            f: {"secrets": {"default_kms_key_arn": KEY_F, "TOKEN": "${env.T}"}}
            for f in ("a", "b")
        }
    )
    assert declared(cfg, "a")[0].path == "/myapp/test/a/TOKEN"
    assert declared(cfg, "b")[0].path == "/myapp/test/b/TOKEN"


def test_version_placeholders_are_replaced_in_project_key():
    cfg = make(
        {"default_kms_key_arn": "k/${lambwright.version}/${version}", "A": "${env.A}"}
    )
    assert declared(cfg)[0].kms_key_arn == "k/2.0/2.0"


def test_version_placeholders_are_replaced_in_function_key():
    cfg = make(
        functions={
            "a": {
                "secrets": {
                    "default_kms_key_arn": "k/${lambwright.version}/${version}",
                    "A": {"value": "${env.A}", "kms_key_arn": "o/${version}"},
                    "B": "${env.B}",
                }
            }
        }
    )
    keys = {s.name: s.kms_key_arn for s in declared(cfg)}
    assert keys == {"A": "o/2.0", "B": "k/2.0/2.0"}


def test_env_placeholder_in_key_is_rejected():
    cfg = make({"default_kms_key_arn": "${env.K}", "A": "${env.A}"})
    with pytest.raises(ConfigurationError, match="env.K"):
        declared(cfg)


def test_project_default_required_even_if_every_secret_has_its_own_key():
    cfg = make({"A": {"value": "${env.A}", "kms_key_arn": KEY_S}})
    with pytest.raises(ConfigurationError, match="default_kms_key_arn"):
        declared(cfg)


def test_function_default_required_even_if_every_secret_has_its_own_key():
    cfg = make(
        functions={"a": {"secrets": {"A": {"value": "${env.A}", "kms_key_arn": KEY_S}}}}
    )
    with pytest.raises(ConfigurationError, match=r"functions\.a\.secrets"):
        declared(cfg)


def test_project_default_cannot_use_lambwright_function():
    cfg = make({"default_kms_key_arn": "k/${lambwright.function}", "A": "${env.A}"})
    with pytest.raises(ConfigurationError, match="only valid inside a function") as e:
        declared(cfg)
    assert "'A'" in str(e.value)


def test_project_secret_own_key_cannot_use_lambwright_function():
    cfg = make(
        {
            "default_kms_key_arn": KEY_P,
            "A": {"value": "${env.A}", "kms_key_arn": "k/${lambwright.function}"},
        }
    )
    with pytest.raises(ConfigurationError, match="only valid inside a function"):
        declared(cfg)


def test_function_scope_keys_can_use_lambwright_function():
    cfg = make(
        functions={
            "a": {
                "secrets": {
                    "default_kms_key_arn": "d/${lambwright.function}",
                    "OWN": {
                        "value": "${env.O}",
                        "kms_key_arn": "o/${lambwright.function}",
                    },
                    "DEFAULTED": "${env.D}",
                }
            }
        }
    )
    keys = {s.name: s.kms_key_arn for s in declared(cfg)}
    assert keys == {"OWN": "o/a", "DEFAULTED": "d/a"}


def test_function_inheriting_project_default_cannot_use_lambwright_function():
    cfg = make(
        {"default_kms_key_arn": "k/${lambwright.function}", "P": "${env.P}"},
        functions={"a": {"secrets": {"A": "${env.A}"}}},
    )
    with pytest.raises(ConfigurationError, match="only valid inside a function"):
        declared(cfg)
