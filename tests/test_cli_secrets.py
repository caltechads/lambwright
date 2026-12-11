"""``lambwright secrets`` and the Env file wiring of the other commands."""

from __future__ import annotations

import io
import re

import pytest
import yaml
from rich.console import Console

from lambwright.cli import release as release_cli
from lambwright.cli import secrets as secrets_cli
from lambwright.cli.cli import cli
from lambwright.exc import ConfigurationError
from tests.fakes import FakeParameterGateway, configured
from tests.test_release_service import FakeGateway

KMS = "arn:aws:kms:us-west-2:1:key/k"
VALUE = "hunter2-sentinel-value"
OLD = "old-sentinel-value"


def write(  # noqa: PLR0913
    tmp_path,
    *,
    secrets=None,
    functions=None,
    env_files=(".env.test",),
    files=None,
    environment_extra=None,
):
    raw = {
        "project": "app",
        "image": "reg/app:${version}",
        "environments": {
            "test": {"profile": "p", "env_files": list(env_files)},
            **(environment_extra or {}),
        },
        "functions": functions if functions is not None else {"a": {}},
    }
    if secrets is not None:
        raw["secrets"] = secrets
    (tmp_path / "lambwright.yml").write_text(yaml.safe_dump(configured(raw)))
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n')
    for name, text in (files if files is not None else {".env.test": ""}).items():
        (tmp_path / name).write_text(text)
    return str(tmp_path / "lambwright.yml")


def project_secret(tmp_path, value=VALUE):
    return write(
        tmp_path,
        secrets={"default_kms_key_arn": KMS, "DB_PASSWORD": "${env.DB_PW}"},
        files={".env.test": f"DB_PW={value}\n"},
    )


@pytest.fixture
def params(monkeypatch):
    """One in-memory Parameter Store shared by every command."""
    fake = FakeParameterGateway()
    for module in (secrets_cli, release_cli):
        monkeypatch.setattr(
            module, "BotocraftParameterGateway", lambda profile, region: fake
        )
    return fake


@pytest.fixture
def errors(monkeypatch):
    """Capture what the rich consoles write."""
    out, err = io.StringIO(), io.StringIO()
    fakes = {
        "console": Console(file=out, width=10000),
        "stderr_console": Console(file=err, width=10000),
    }
    import sys

    for name, module in list(sys.modules.items()):
        if name.startswith("lambwright.cli"):
            for attr, fake in fakes.items():
                if hasattr(module, attr):
                    monkeypatch.setattr(module, attr, fake)
    return out, err


def everything(result, consoles):
    return "\n".join([result.output, result.stderr, *(c.getvalue() for c in consoles)])


def test_diff_output_has_no_values(runner, tmp_path, params, errors):
    params.put("/app/test/DB_PASSWORD", OLD, KMS)
    cfg = project_secret(tmp_path)
    result = runner.invoke(cli, ["secrets", "diff", "test", "--config", cfg])
    assert result.exit_code == 0, everything(result, errors)
    text = everything(result, errors)
    assert "/app/test/DB_PASSWORD" in text
    assert "changed" in text
    assert VALUE not in text
    assert OLD not in text


def test_show_prints_version_never_value(runner, tmp_path, params, errors):
    params.put("/app/test/DB_PASSWORD", OLD, KMS)
    params.put("/app/test/DB_PASSWORD", VALUE, KMS)
    cfg = project_secret(tmp_path)
    result = runner.invoke(cli, ["secrets", "show", "test", "--config", cfg])
    assert result.exit_code == 0, everything(result, errors)
    [line] = [x for x in errors[0].getvalue().splitlines() if "DB_PASSWORD" in x]
    assert "/app/test/DB_PASSWORD" in line
    assert "project" in line
    assert re.search(r"\b2\b", line)
    assert VALUE not in everything(result, errors)
    assert OLD not in everything(result, errors)


def test_create_writes_then_update_and_delete(runner, tmp_path, params, errors):
    cfg = project_secret(tmp_path)
    created = runner.invoke(cli, ["secrets", "create", "test", "--config", cfg])
    assert created.exit_code == 0, everything(created, errors)
    assert params.puts == [("/app/test/DB_PASSWORD", KMS)]
    project_secret(tmp_path, value="rotated-value")
    updated = runner.invoke(cli, ["secrets", "update", "test", "--config", cfg])
    assert updated.exit_code == 0, everything(updated, errors)
    assert params.get("/app/test/DB_PASSWORD").version == 2  # noqa: PLR2004
    deleted = runner.invoke(cli, ["secrets", "delete", "test", "--config", cfg])
    assert deleted.exit_code == 0, everything(deleted, errors)
    assert params.get("/app/test/DB_PASSWORD") is None
    for result in (created, updated, deleted):
        text = everything(result, errors)
        assert VALUE not in text
        assert "rotated-value" not in text


def test_create_exit_2_when_default_kms_key_arn_missing(
    runner, tmp_path, params, errors
):
    cfg = write(
        tmp_path,
        secrets={"DB_PASSWORD": "${env.DB_PW}"},
        files={".env.test": f"DB_PW={VALUE}\n"},
    )
    result = runner.invoke(cli, ["secrets", "create", "test", "--config", cfg])
    assert result.exit_code == 2  # noqa: PLR2004
    assert "default_kms_key_arn" in errors[1].getvalue()
    assert params.puts == []


def test_secrets_command_exits_2_when_no_secrets_are_defined_anywhere(
    runner, tmp_path, params, errors
):
    cfg = write(tmp_path)
    for action in ("create", "update", "show", "diff", "delete"):
        result = runner.invoke(cli, ["secrets", action, "test", "--config", cfg])
        assert result.exit_code == 2, action  # noqa: PLR2004
        assert "no secrets defined" in errors[1].getvalue()


def test_create_exit_2_when_env_file_missing_names_path(
    runner, tmp_path, params, errors
):
    cfg = write(
        tmp_path,
        secrets={"default_kms_key_arn": KMS, "DB_PASSWORD": "${env.DB_PW}"},
        env_files=[".env.missing"],
    )
    result = runner.invoke(cli, ["secrets", "create", "test", "--config", cfg])
    assert result.exit_code == 2  # noqa: PLR2004
    assert ".env.missing" in errors[1].getvalue()


def test_create_exit_2_when_env_key_missing_names_key(runner, tmp_path, params, errors):
    cfg = write(
        tmp_path,
        secrets={"default_kms_key_arn": KMS, "DB_PASSWORD": "${env.DB_PW}"},
    )
    result = runner.invoke(cli, ["secrets", "create", "test", "--config", cfg])
    assert result.exit_code == 2  # noqa: PLR2004
    assert "DB_PW" in errors[1].getvalue()


def two_functions(tmp_path):
    secrets = {"default_kms_key_arn": KMS, "TOKEN": "${env.TOKEN}"}
    return write(
        tmp_path,
        secrets={"default_kms_key_arn": KMS, "SHARED": "${env.SHARED}"},
        functions={
            "a": {
                "env_files": [".env.a"],
                "secrets": secrets,
                "environment": {"WHO": "${env.WHO}"},
            },
            "b": {
                "env_files": ".env.b",
                "secrets": secrets,
                "environment": {"WHO": "${env.WHO}"},
            },
        },
        files={
            ".env.test": "SHARED=shared-value\nWHO=environment\n",
            ".env.a": "TOKEN=token-a\nWHO=from-a\n",
            ".env.b": "TOKEN=token-b\nWHO=from-b\n",
        },
    )


def test_function_option_limits_scope(runner, tmp_path, params, errors):
    cfg = two_functions(tmp_path)
    result = runner.invoke(
        cli, ["secrets", "create", "test", "--config", cfg, "--function", "a"]
    )
    assert result.exit_code == 0, everything(result, errors)
    assert sorted(p for p, _ in params.puts) == [
        "/app/test/SHARED",
        "/app/test/a/TOKEN",
    ]
    out = errors[0].getvalue()
    assert "/app/test/b/TOKEN" not in out


def test_each_function_secret_gets_its_own_layered_value(
    runner, tmp_path, params, errors
):
    cfg = two_functions(tmp_path)
    result = runner.invoke(cli, ["secrets", "create", "test", "--config", cfg])
    assert result.exit_code == 0, everything(result, errors)
    assert params.get("/app/test/a/TOKEN").value == "token-a"
    assert params.get("/app/test/b/TOKEN").value == "token-b"
    assert params.get("/app/test/SHARED").value == "shared-value"
    text = everything(result, errors)
    for value in ("token-a", "token-b", "shared-value"):
        assert value not in text


def test_project_secret_is_labelled_with_every_function(
    runner, tmp_path, params, errors
):
    cfg = two_functions(tmp_path)
    result = runner.invoke(cli, ["secrets", "diff", "test", "--config", cfg])
    assert result.exit_code == 0, everything(result, errors)
    lines = errors[0].getvalue().splitlines()
    [shared] = [line for line in lines if "/app/test/SHARED" in line]
    assert "project" in shared
    assert "a, b" in shared
    [only_b] = [line for line in lines if "/app/test/b/TOKEN" in line]
    assert "function" in only_b
    assert " a" not in only_b.split("b/TOKEN")[0].split("function")[-1]


class RecordingLambda(FakeGateway):
    """Lambda fake that keeps every Function's configured environment."""

    instances: list[RecordingLambda] = []  # noqa: RUF012

    def __init__(self, profile=None, region=None):
        super().__init__()
        self.environments: dict[str, dict[str, str]] = {}
        RecordingLambda.instances.append(self)

    def update_configuration(self, spec, *, send_vpc):
        self.environments[spec.function_name] = dict(spec.environment)


class TagOk:
    def __init__(self, profile=None, region=None):
        pass

    def tag_exists(self, image):
        return True


@pytest.fixture
def lambda_fake(monkeypatch):
    RecordingLambda.instances = []
    monkeypatch.setattr(release_cli, "BotocraftGateway", RecordingLambda)
    monkeypatch.setattr(release_cli, "BotocraftEcrGateway", TagOk)
    return RecordingLambda


def test_release_works_when_config_has_no_secrets_section(
    runner, tmp_path, params, errors, lambda_fake
):
    cfg = write(tmp_path, files={".env.test": "WHO=x\n"})
    result = runner.invoke(cli, ["release", "test", "--config", cfg])
    assert result.exit_code == 0, everything(result, errors)
    assert lambda_fake.instances[0].environments == {"app-a-test": {}}


def test_release_uses_function_env_files_layer(
    runner, tmp_path, params, errors, lambda_fake
):
    cfg = two_functions(tmp_path)
    for path, value in (
        ("/app/test/SHARED", "shared-value"),
        ("/app/test/a/TOKEN", "token-a"),
        ("/app/test/b/TOKEN", "token-b"),
    ):
        params.put(path, value, KMS)
    result = runner.invoke(cli, ["release", "test", "--config", cfg])
    assert result.exit_code == 0, everything(result, errors)
    envs = lambda_fake.instances[0].environments
    assert envs["app-a-test"] == {
        "WHO": "from-a",
        "SHARED": "ssm:/app/test/SHARED:1",
        "TOKEN": "ssm:/app/test/a/TOKEN:1",
    }
    assert envs["app-b-test"] == {
        "WHO": "from-b",
        "SHARED": "ssm:/app/test/SHARED:1",
        "TOKEN": "ssm:/app/test/b/TOKEN:1",
    }


def test_environment_layer_alone_without_function_files(
    runner, tmp_path, params, errors, lambda_fake
):
    cfg = write(
        tmp_path,
        functions={"a": {"environment": {"WHO": "${env.WHO}"}}},
        files={".env.test": "WHO=environment\n"},
    )
    result = runner.invoke(cli, ["release", "test", "--config", cfg])
    assert result.exit_code == 0, everything(result, errors)
    assert lambda_fake.instances[0].environments["app-a-test"] == {"WHO": "environment"}


def test_no_env_files_and_env_reference_fails_naming_the_key(
    runner, tmp_path, params, errors, lambda_fake
):
    cfg = write(
        tmp_path, functions={"a": {"environment": {"WHO": "${env.WHO}"}}}, env_files=()
    )
    result = runner.invoke(cli, ["release", "test", "--config", cfg])
    assert result.exit_code == 2  # noqa: PLR2004
    assert "no value for ${env.WHO}" in errors[1].getvalue()


def test_promote_and_demote_read_no_parameter(
    runner, tmp_path, errors, lambda_fake, monkeypatch
):
    def refuse(profile, region):
        raise AssertionError("Parameter Store must not be used")

    monkeypatch.setattr(release_cli, "BotocraftParameterGateway", refuse)
    cfg = project_secret(tmp_path)
    promote = runner.invoke(cli, ["promote", "test", "--version", "1", "--config", cfg])
    demote = runner.invoke(cli, ["demote", "test", "--config", cfg])
    assert promote.exit_code == 0, everything(promote, errors)
    assert demote.exit_code == 0, everything(demote, errors)


def test_release_without_ssm_references_builds_no_parameter_gateway(
    runner, tmp_path, errors, lambda_fake, monkeypatch
):
    def refuse(profile, region):
        raise AssertionError("Parameter Store must not be used")

    monkeypatch.setattr(release_cli, "BotocraftParameterGateway", refuse)
    cfg = write(tmp_path)
    result = runner.invoke(cli, ["release", "test", "--config", cfg])
    assert result.exit_code == 0, everything(result, errors)


ENV_FILE_COMMANDS = {
    "release": ["release", "test"],
    "promote": ["promote", "test", "--version", "1"],
    "demote": ["demote", "test"],
    "plan": ["plan", "test"],
    "status": ["status", "test"],
    "validate": ["validate", "test"],
}


@pytest.mark.parametrize("command", sorted(ENV_FILE_COMMANDS))
def test_env_file_option_is_gone(runner, tmp_path, command):
    env = tmp_path / ".env"
    env.write_text("A=1\n")
    cfg = write(tmp_path)
    result = runner.invoke(
        cli, [*ENV_FILE_COMMANDS[command], "--config", cfg, "--env-file", str(env)]
    )
    assert result.exit_code == 2  # noqa: PLR2004
    assert "No such option '--env-file'" in result.output


class FailingPut(FakeParameterGateway):
    """Every write fails with a message that echoes the value, as AWS might."""

    def __init__(self, error):
        super().__init__()
        self.error = error

    def put(self, name, value, kms_key_arn):
        raise self.error(f"cannot write {name} = {value!r} / {value}")


@pytest.mark.parametrize(
    ("error", "code"),
    [(ConfigurationError, 1), (RuntimeError, 1)],
    ids=["lambwright-error", "aws-error"],
)
@pytest.mark.parametrize("verbose", [False, True], ids=["quiet", "verbose"])
def test_write_failure_exits_1_and_never_shows_the_value(  # noqa: PLR0913
    runner, tmp_path, errors, monkeypatch, error, code, verbose
):
    fake = FailingPut(error)
    monkeypatch.setattr(
        secrets_cli, "BotocraftParameterGateway", lambda profile, region: fake
    )
    cfg = project_secret(tmp_path)
    args = ["--verbose"] if verbose else []
    result = runner.invoke(cli, [*args, "secrets", "create", "test", "--config", cfg])
    assert result.exit_code == code
    text = everything(result, errors)
    assert "/app/test/DB_PASSWORD" in errors[1].getvalue()
    assert VALUE not in text


def test_write_failure_control_shows_the_value_without_the_mask(
    runner, tmp_path, errors, monkeypatch
):
    """Positive control: without the Env mask the failing write leaks the value."""
    from lambwright.services import env_files

    fake = FailingPut(ConfigurationError)
    monkeypatch.setattr(
        secrets_cli, "BotocraftParameterGateway", lambda profile, region: fake
    )
    monkeypatch.setattr(env_files.FunctionEnvValues, "redact", lambda self, text: text)
    cfg = project_secret(tmp_path)
    result = runner.invoke(cli, ["secrets", "create", "test", "--config", cfg])
    assert result.exit_code == 1
    assert VALUE in everything(result, errors)


def test_show_marks_a_parameter_not_yet_written(runner, tmp_path, params, errors):
    cfg = write(
        tmp_path,
        secrets={"default_kms_key_arn": KMS, "DB_PASSWORD": "${env.DB_PW}"},
        functions={"a": {}},
        files={".env.test": "DB_PW=x-long-enough\n"},
    )
    result = runner.invoke(cli, ["secrets", "show", "test", "--config", cfg])
    assert result.exit_code == 0, everything(result, errors)
    assert "missing" in errors[0].getvalue()


# --- Env files are read only when their values are needed -------------------


def secret_only_no_env_file(tmp_path):
    """A Secret reads ``${env.DB_PW}``; nothing else does; no Env file exists."""
    return write(
        tmp_path,
        secrets={"default_kms_key_arn": KMS, "DB_PASSWORD": "${env.DB_PW}"},
        files={},
    )


def test_release_needs_no_env_file_when_only_secrets_reference_env(
    runner, tmp_path, params, errors, lambda_fake
):
    params.put("/app/test/DB_PASSWORD", VALUE, KMS)
    cfg = secret_only_no_env_file(tmp_path)
    result = runner.invoke(cli, ["release", "test", "--config", cfg])
    assert result.exit_code == 0, everything(result, errors)
    assert lambda_fake.instances[0].environments["app-a-test"] == {
        "DB_PASSWORD": "ssm:/app/test/DB_PASSWORD:1"
    }


@pytest.mark.parametrize(
    "args", [["demote", "test"], ["promote", "test", "--version", "1"]]
)
def test_promote_and_demote_need_no_env_file(
    runner, tmp_path, params, errors, lambda_fake, args
):
    cfg = secret_only_no_env_file(tmp_path)
    result = runner.invoke(cli, [*args, "--config", cfg])
    assert result.exit_code == 0, everything(result, errors)


@pytest.mark.parametrize("action", ["show", "delete"])
def test_show_and_delete_need_no_env_file(runner, tmp_path, params, errors, action):
    params.put("/app/test/DB_PASSWORD", VALUE, KMS)
    cfg = secret_only_no_env_file(tmp_path)
    result = runner.invoke(cli, ["secrets", action, "test", "--config", cfg])
    assert result.exit_code == 0, everything(result, errors)


@pytest.mark.parametrize("action", ["create", "update", "diff"])
def test_value_commands_exit_2_naming_a_missing_env_file(
    runner, tmp_path, params, errors, action
):
    params.put("/app/test/DB_PASSWORD", VALUE, KMS)
    cfg = secret_only_no_env_file(tmp_path)
    result = runner.invoke(cli, ["secrets", action, "test", "--config", cfg])
    assert result.exit_code == 2  # noqa: PLR2004
    assert "cannot read Env file" in errors[1].getvalue()
    assert ".env.test" in errors[1].getvalue()
    assert params.puts == [("/app/test/DB_PASSWORD", KMS)]


def test_release_still_needs_the_env_file_for_env_in_settings(
    runner, tmp_path, params, errors, lambda_fake
):
    cfg = write(
        tmp_path, functions={"a": {"environment": {"WHO": "${env.WHO}"}}}, files={}
    )
    result = runner.invoke(cli, ["release", "test", "--config", cfg])
    assert result.exit_code == 2  # noqa: PLR2004
    assert "cannot read Env file" in errors[1].getvalue()
    assert ".env.test" in errors[1].getvalue()


def test_release_reads_only_the_files_of_functions_that_use_env(
    runner, tmp_path, params, errors, lambda_fake
):
    cfg = write(
        tmp_path,
        functions={
            "a": {"environment": {"WHO": "${env.WHO}"}},
            "b": {"env_files": [".env.b-missing"]},
        },
        files={".env.test": "WHO=x\n"},
    )
    result = runner.invoke(cli, ["release", "test", "--config", cfg])
    assert result.exit_code == 0, everything(result, errors)


def test_validate_reports_a_missing_env_file_only_when_values_are_needed(
    runner, tmp_path, errors
):
    cfg = secret_only_no_env_file(tmp_path)
    ok = runner.invoke(cli, ["validate", "test", "--config", cfg])
    assert ok.exit_code == 0, ok.output
    cfg = write(
        tmp_path, functions={"a": {"environment": {"WHO": "${env.WHO}"}}}, files={}
    )
    bad = runner.invoke(cli, ["validate", "test", "--config", cfg])
    assert bad.exit_code == 2  # noqa: PLR2004
    assert ".env.test" in bad.output


@pytest.mark.parametrize("verbose", [False, True], ids=["quiet", "verbose"])
def test_non_utf8_env_file_exits_2_naming_only_the_file(  # noqa: PLR0913
    runner, tmp_path, params, errors, verbose
):
    cfg = secret_only_no_env_file(tmp_path)
    (tmp_path / ".env.test").write_bytes(b"DB_PW=p\xe9ssw0rd\n")
    args = ["--verbose"] if verbose else []
    result = runner.invoke(cli, [*args, "secrets", "create", "test", "--config", cfg])
    assert result.exit_code == 2  # noqa: PLR2004
    text = everything(result, errors)
    assert ".env.test" in errors[1].getvalue()
    assert "UTF-8" in errors[1].getvalue()
    for leak in ("0xe9", "\\xe9", "\xe9", "ssw0rd", "position", "Traceback"):
        assert leak not in text, leak
    assert params.puts == []
