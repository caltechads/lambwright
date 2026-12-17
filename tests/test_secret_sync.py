"""``secrets sync``: pinned Parameter versions written to a local 0600 file."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import boto3
import pytest
from botocore.stub import Stubber

from lambwright.cli import secrets as secrets_cli
from lambwright.cli.cli import cli
from lambwright.exc import ConfigurationError
from lambwright.services.env_files import mask_values
from lambwright.services.gateway import (
    BotocraftGateway,
    BotocraftParameterGateway,
    LazyParameterGateway,
    StoredParameter,
)
from lambwright.services.secret_service import SecretService
from tests.fakes import FakeParameterGateway
from tests.test_cli_secrets import KMS, everything, write
from tests.test_cli_secrets import errors as errors  # noqa: PLC0414
from tests.test_release_service import FakeGateway

OLD = "old-sentinel-value"
NEW = "new-sentinel-value"
PATH = "/app/test/DB_PASSWORD"


def versions() -> FakeParameterGateway:
    """A Parameter with version 1 ``OLD`` and version 2 ``NEW``."""
    fake = FakeParameterGateway()
    fake.put(PATH, OLD, KMS)
    fake.put(PATH, NEW, KMS)
    return fake


def mode(path) -> int:
    return stat.S_IMODE(Path(path).stat().st_mode)


# --- service ---------------------------------------------------------------


def test_sync_writes_pinned_versions_not_current(tmp_path):
    out = tmp_path / "local.env"
    written = SecretService(versions()).sync(
        {"DB_PASSWORD": f"ssm:{PATH}:1", "WHO": "plain"}, out
    )
    assert written == ["DB_PASSWORD"]
    assert out.read_text() == f"DB_PASSWORD={OLD}\n"


def test_sync_skips_values_that_are_not_pinned_ssm_references(tmp_path):
    out = tmp_path / "local.env"
    env = {
        "A": "ssm:/app/x",  # unpinned
        "B": "plain",
        "C": "ssm:relative:1",
        "D": f"ssm:{PATH}:1:2",
    }
    assert SecretService(versions()).sync(env, out) == []
    assert out.read_text() == ""


def test_sync_returns_sorted_names(tmp_path):
    out = tmp_path / "local.env"
    env = {"Z": f"ssm:{PATH}:1", "A": f"ssm:{PATH}:2"}
    assert SecretService(versions()).sync(env, out) == ["A", "Z"]
    assert out.read_text() == f"A={NEW}\nZ={OLD}\n"


def test_sync_output_mode_is_0600(tmp_path):
    out = tmp_path / "local.env"
    SecretService(versions()).sync({"K": f"ssm:{PATH}:1"}, out)
    assert mode(out) == 0o600


def test_sync_output_mode_is_0600_even_with_a_permissive_umask(tmp_path):
    old = os.umask(0)
    try:
        out = tmp_path / "local.env"
        SecretService(versions()).sync({"K": f"ssm:{PATH}:1"}, out)
    finally:
        os.umask(old)
    assert mode(out) == 0o600


def test_sync_backs_up_existing_output(tmp_path):
    out = tmp_path / "local.env"
    out.write_text("PREVIOUS=1\n")
    out.chmod(0o644)
    bak = tmp_path / "local.env.bak"
    bak.write_text("OLDER=1\n")
    SecretService(versions()).sync({"K": f"ssm:{PATH}:1"}, out)
    assert bak.read_text() == "PREVIOUS=1\n"
    assert mode(bak) == 0o600
    assert mode(out) == 0o600
    assert out.read_text() == f"K={OLD}\n"


def test_sync_missing_version_names_path_and_version(tmp_path):
    out = tmp_path / "local.env"
    with pytest.raises(ConfigurationError) as caught:
        SecretService(versions()).sync({"K": f"ssm:{PATH}:9"}, out)
    assert PATH in str(caught.value)
    assert "9" in str(caught.value)
    assert not out.exists()


def test_sync_leaves_existing_output_alone_when_a_read_fails(tmp_path):
    out = tmp_path / "local.env"
    out.write_text("PREVIOUS=1\n")
    with pytest.raises(ConfigurationError):
        SecretService(versions()).sync({"K": f"ssm:{PATH}:9"}, out)
    assert out.read_text() == "PREVIOUS=1\n"
    assert not (tmp_path / "local.env.bak").exists()


def test_sync_rejects_a_value_with_a_newline_naming_only_the_key(tmp_path):
    fake = FakeParameterGateway()
    fake.put(PATH, "line1\nSECRET-TAIL", KMS)
    out = tmp_path / "local.env"
    with pytest.raises(ConfigurationError) as caught:
        SecretService(fake).sync({"DB_PASSWORD": f"ssm:{PATH}:1"}, out)
    assert "DB_PASSWORD" in str(caught.value)
    assert "SECRET-TAIL" not in str(caught.value)
    assert not out.exists()


def test_sync_refuses_a_directory(tmp_path):
    with pytest.raises(ConfigurationError, match="directory"):
        SecretService(versions()).sync({}, tmp_path)


def test_sync_exposes_the_values_it_read_for_masking(tmp_path):
    service = SecretService(versions())
    service.sync({"K": f"ssm:{PATH}:1"}, tmp_path / "o")
    assert mask_values(f"boom {OLD}", service.read_values) == "boom ***"


# --- gateways --------------------------------------------------------------


@pytest.fixture
def param_gw():
    from botocraft.services.ssm import Parameter

    session = boto3.Session(
        aws_access_key_id="x", aws_secret_access_key="x", region_name="us-west-2"
    )
    g = BotocraftParameterGateway.__new__(BotocraftParameterGateway)
    g._params = Parameter.objects.using(session)
    return g


def test_get_version_asks_for_the_exact_version(param_gw):
    with Stubber(param_gw._params.client) as stub:
        stub.add_response(
            "get_parameters",
            {
                "Parameters": [
                    {"Name": PATH, "Type": "SecureString", "Value": "v", "Version": 3}
                ]
            },
            {"Names": [f"{PATH}:3"], "WithDecryption": True},
        )
        got = param_gw.get_version(PATH, 3)
        stub.assert_no_pending_responses()
    assert got == StoredParameter(value="v", version=3)
    assert "v'" not in repr(got)


def test_get_version_is_none_when_missing(param_gw):
    with Stubber(param_gw._params.client) as stub:
        stub.add_response(
            "get_parameters",
            {"Parameters": [], "InvalidParameters": [f"{PATH}:3"]},
            {"Names": [f"{PATH}:3"], "WithDecryption": True},
        )
        assert param_gw.get_version(PATH, 3) is None


def test_get_version_is_none_on_parameter_not_found(param_gw):
    with Stubber(param_gw._params.client) as stub:
        stub.add_client_error("get_parameters", "ParameterNotFound")
        assert param_gw.get_version(PATH, 3) is None


def test_lazy_gateway_delegates_get_version():
    fake = versions()
    lazy = LazyParameterGateway(lambda: fake)
    assert lazy.get_version(PATH, 1) == StoredParameter(value=OLD, version=1)


@pytest.fixture
def lambda_gw():
    from botocraft.services.lambda_ import LambdaAlias, LambdaFunction

    session = boto3.Session(
        aws_access_key_id="x", aws_secret_access_key="x", region_name="us-west-2"
    )
    g = BotocraftGateway.__new__(BotocraftGateway)
    g._fns = LambdaFunction.objects.using(session)
    g._aliases = LambdaAlias.objects.using(session)
    return g


def test_get_environment_reads_the_version_the_alias_points_to(lambda_gw):
    with (
        Stubber(lambda_gw._aliases.client) as alias_stub,
        Stubber(lambda_gw._fns.client) as fn_stub,
    ):
        alias_stub.add_response(
            "get_alias",
            {"AliasArn": "a", "Name": "live", "FunctionVersion": "4"},
            {"FunctionName": "f", "Name": "live"},
        )
        fn_stub.add_response(
            "get_function",
            {
                "Configuration": {
                    "FunctionName": "f",
                    "Version": "4",
                    "Environment": {"Variables": {"K": "ssm:/p:1", "W": "x"}},
                }
            },
            {"FunctionName": "f", "Qualifier": "4"},
        )
        assert lambda_gw.get_environment("f", "live") == {"K": "ssm:/p:1", "W": "x"}
        alias_stub.assert_no_pending_responses()
        fn_stub.assert_no_pending_responses()


def test_get_environment_is_empty_without_variables(lambda_gw):
    with (
        Stubber(lambda_gw._aliases.client) as alias_stub,
        Stubber(lambda_gw._fns.client) as fn_stub,
    ):
        alias_stub.add_response(
            "get_alias",
            {"AliasArn": "a", "Name": "live", "FunctionVersion": "4"},
            {"FunctionName": "f", "Name": "live"},
        )
        fn_stub.add_response(
            "get_function",
            {"Configuration": {"FunctionName": "f", "Version": "4"}},
            {"FunctionName": "f", "Qualifier": "4"},
        )
        assert lambda_gw.get_environment("f", "live") == {}


# --- CLI -------------------------------------------------------------------


@pytest.fixture
def live(monkeypatch):
    """A Lambda fake whose live Version pins version 1 and has a plain value."""
    fake = FakeGateway()
    fake.live_environment = {
        "DB_PASSWORD": f"ssm:{PATH}:1",
        "WHO": "plain",
    }
    monkeypatch.setattr(secrets_cli, "BotocraftGateway", lambda profile, region: fake)
    params = versions()
    monkeypatch.setattr(
        secrets_cli, "BotocraftParameterGateway", lambda profile, region: params
    )
    return fake


def cfg(tmp_path, **kwargs):
    return write(tmp_path, **kwargs)


def sync(runner, config, *extra, verbose=False):
    args = ["secrets", "sync", "test", "--config", config, "--function", "a", *extra]
    return runner.invoke(cli, ["--verbose", *args] if verbose else args)


def test_cli_sync_writes_file_and_prints_only_names(runner, tmp_path, live, errors):
    config = cfg(tmp_path)
    out = tmp_path / "local.env"
    result = sync(runner, config, "--output", str(out))
    assert result.exit_code == 0, everything(result, errors)
    assert out.read_text() == f"DB_PASSWORD={OLD}\n"
    assert mode(out) == 0o600
    text = everything(result, errors)
    assert "DB_PASSWORD" in text
    assert str(out) in text
    assert OLD not in text
    assert NEW not in text


def test_cli_sync_output_not_echoed_on_error(runner, tmp_path, live, errors):
    live.live_environment["OTHER"] = f"ssm:{PATH}:9"
    config = cfg(tmp_path)
    result = sync(runner, config, "--output", str(tmp_path / "local.env"), verbose=True)
    assert result.exit_code == 2
    text = everything(result, errors)
    assert PATH in text
    assert OLD not in text
    assert NEW not in text


def test_cli_sync_masks_a_read_value_in_a_late_error(
    runner, tmp_path, live, errors, monkeypatch
):
    def boom(self, environment_values, output):
        self._gw.get_version(PATH, 1)
        self._values.append(OLD)
        raise RuntimeError(f"leaked {OLD}")

    monkeypatch.setattr(SecretService, "sync", boom)
    result = sync(runner, cfg(tmp_path), "--output", str(tmp_path / "o"), verbose=True)
    assert result.exit_code == 1
    assert OLD not in everything(result, errors)


def test_cli_sync_refuses_to_write_a_listed_env_file(runner, tmp_path, live, errors):
    config = cfg(tmp_path, files={".env.test": "KEEP=1\n"})
    result = sync(runner, config, "--output", str(tmp_path / ".env.test"))
    assert result.exit_code == 2
    assert ".env.test" in everything(result, errors)
    assert (tmp_path / ".env.test").read_text() == "KEEP=1\n"
    assert not (tmp_path / ".env.test.bak").exists()


def test_cli_sync_refuses_a_listed_env_file_through_a_different_spelling(
    runner, tmp_path, live, errors
):
    config = cfg(tmp_path, files={".env.test": "KEEP=1\n"})
    result = sync(
        runner, config, "--output", str(tmp_path / "sub" / ".." / ".env.test")
    )
    assert result.exit_code == 2
    assert (tmp_path / ".env.test").read_text() == "KEEP=1\n"


def test_cli_sync_refuses_a_function_env_file(runner, tmp_path, live, errors):
    config = cfg(
        tmp_path,
        functions={"a": {"env_files": ["fn.env"]}},
        files={".env.test": "", "fn.env": "KEEP=1\n"},
    )
    result = sync(runner, config, "--output", str(tmp_path / "fn.env"))
    assert result.exit_code == 2
    assert (tmp_path / "fn.env").read_text() == "KEEP=1\n"


def test_cli_sync_output_is_required(runner, tmp_path, live, errors):
    result = sync(runner, cfg(tmp_path))
    assert result.exit_code == 2


def test_cli_sync_function_is_required(runner, tmp_path, live, errors):
    result = runner.invoke(
        cli,
        [
            "secrets", "sync", "test", "--config", cfg(tmp_path),
            "--output", str(tmp_path / "o"),
        ],
    )  # fmt: skip
    assert result.exit_code == 2


def test_cli_sync_unknown_function_is_a_config_error(runner, tmp_path, live, errors):
    result = runner.invoke(
        cli,
        [
            "secrets", "sync", "test", "--config", cfg(tmp_path),
            "--function", "nope", "--output", str(tmp_path / "o"),
        ],
    )  # fmt: skip
    assert result.exit_code == 2


def test_cli_sync_refuses_a_directory_output(runner, tmp_path, live, errors):
    result = sync(runner, cfg(tmp_path), "--output", str(tmp_path))
    assert result.exit_code == 2


def test_cli_sync_needs_no_declared_secrets(runner, tmp_path, live, errors):
    config = cfg(tmp_path)  # no ``secrets:`` section
    result = sync(runner, config, "--output", str(tmp_path / "o"))
    assert result.exit_code == 0, everything(result, errors)


def test_cli_sync_works_without_the_env_file(runner, tmp_path, live, errors):
    """Sync exists to rebuild a lost Env file, so it must not need one."""
    config = cfg(
        tmp_path,
        secrets={"default_kms_key_arn": KMS, "DB_PASSWORD": "${env.DB_PW}"},
        files={},
    )
    out = tmp_path / ".env.rebuilt"
    result = sync(runner, config, "--output", str(out))
    assert result.exit_code == 0, everything(result, errors)
    assert out.read_text() == f"DB_PASSWORD={OLD}\n"


def test_cli_sync_refuses_when_the_backup_is_a_listed_env_file(
    runner, tmp_path, live, errors
):
    config = cfg(
        tmp_path,
        env_files=[".env.test", "local.env.bak"],
        files={".env.test": "", "local.env.bak": "KEEP=1\n"},
    )
    out = tmp_path / "local.env"
    out.write_text("PREVIOUS=1\n")
    result = sync(runner, config, "--output", str(out))
    assert result.exit_code == 2
    assert "local.env.bak" in everything(result, errors)
    assert (tmp_path / "local.env.bak").read_text() == "KEEP=1\n"
    assert out.read_text() == "PREVIOUS=1\n"


def test_sync_never_changes_the_mode_of_a_symlinked_outputs_target(tmp_path):
    target = tmp_path / "target.env"
    target.write_text("PREVIOUS=1\n")
    target.chmod(0o644)
    out = tmp_path / "local.env"
    out.symlink_to(target)
    SecretService(versions()).sync({"K": f"ssm:{PATH}:1"}, out)
    assert mode(target) == 0o644
    assert (tmp_path / "local.env.bak").is_symlink()
    assert mode(out) == 0o600
    assert out.read_text() == f"K={OLD}\n"
