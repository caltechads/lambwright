"""SecretService: diff, create, update and delete Secrets."""

from __future__ import annotations

import pytest

from lambwright.exc import ConfigurationError, LambwrightError
from lambwright.models.config import SecretSpec
from lambwright.services.env_files import EnvValues
from lambwright.services.secret_service import SecretService
from tests.fakes import FakeParameterGateway

KEY = "arn:aws:kms:us-east-1:111111111111:key/abc"
OTHER_KEY = "arn:aws:kms:us-east-1:111111111111:key/other"


def spec(name, scope="function", path=None, key=KEY, env_key=None):
    return SecretSpec(
        name=name,
        scope=scope,
        path=path or f"/app/{name}",
        kms_key_arn=key,
        env_key=env_key or name.upper(),
    )


def env(**values):
    return EnvValues(values=dict(values), origin=dict.fromkeys(values, "x.env"))


def build(progress=None):
    gw = FakeParameterGateway()
    messages = []
    svc = SecretService(gw, progress or messages.append)
    return svc, gw, messages


def test_diff_reports_new_changed_same_without_values():
    svc, gw, _ = build()
    gw.put("/app/same", "s3cret-same", KEY)
    gw.put("/app/changed", "old-value", KEY)
    gw.puts.clear()
    changes = svc.diff(
        [spec("new"), spec("changed"), spec("same")],
        env(NEW="n", CHANGED="new-value", SAME="s3cret-same"),
    )
    assert {c.name: c.status for c in changes} == {
        "new": "new",
        "changed": "changed",
        "same": "same",
    }
    assert gw.puts == []
    assert "new-value" not in repr(changes)
    assert "s3cret-same" not in repr(changes)


def test_create_writes_new_and_refuses_existing_before_any_write():
    svc, gw, _ = build()
    changes = svc.create([spec("a"), spec("b")], env(A="1", B="2"))
    assert [c.status for c in changes] == ["new", "new"]
    assert [p[0] for p in gw.puts] == ["/app/a", "/app/b"]
    gw.puts.clear()
    with pytest.raises(ConfigurationError, match="/app/b"):
        svc.create([spec("c"), spec("b")], env(C="1", B="3"))
    assert gw.puts == []


def test_create_skips_same():
    svc, gw, _ = build()
    gw.put("/app/a", "1", KEY)
    gw.puts.clear()
    changes = svc.create([spec("a"), spec("b")], env(A="1", B="2"))
    assert {c.name: c.status for c in changes} == {"a": "same", "b": "new"}
    assert [p[0] for p in gw.puts] == ["/app/b"]


def test_update_writes_only_changed_and_refuses_missing_before_any_write():
    svc, gw, _ = build()
    gw.put("/app/a", "1", KEY)
    gw.put("/app/b", "2", KEY)
    gw.puts.clear()
    changes = svc.update([spec("a"), spec("b")], env(A="1", B="22"))
    assert {c.name: c.status for c in changes} == {"a": "same", "b": "changed"}
    assert [p[0] for p in gw.puts] == ["/app/b"]
    gw.puts.clear()
    with pytest.raises(ConfigurationError, match="/app/missing"):
        svc.update([spec("a"), spec("missing")], env(A="9", MISSING="x"))
    assert gw.puts == []


def test_every_write_passes_the_resolved_kms_key_arn():
    svc, gw, _ = build()
    svc.create([spec("a"), spec("b", key=OTHER_KEY)], env(A="1", B="2"))
    assert gw.puts == [("/app/a", KEY), ("/app/b", OTHER_KEY)]


def test_project_secret_written_once_for_many_functions():
    svc, gw, _ = build()
    shared = spec("shared", scope="project", path="/app/shared")
    changes = svc.create(
        [shared, spec("a"), shared, spec("b"), shared], env(SHARED="v", A="1", B="2")
    )
    assert [c.path for c in changes] == ["/app/shared", "/app/a", "/app/b"]
    assert [p[0] for p in gw.puts] == ["/app/shared", "/app/a", "/app/b"]


def test_project_secret_conflicting_declarations_raise():
    svc, gw, _ = build()
    a = spec("shared", scope="project", path="/app/shared")
    b = spec("shared", scope="project", path="/app/shared", key=OTHER_KEY)
    with pytest.raises(ConfigurationError, match="/app/shared"):
        svc.create([a, b], env(SHARED="v"))
    assert gw.puts == []


def test_missing_env_key_raises_before_any_write_naming_key():
    svc, gw, _ = build()
    with pytest.raises(ConfigurationError, match="B_KEY") as err:
        svc.create([spec("a"), spec("b", env_key="B_KEY")], env(A="topsecret"))
    assert "topsecret" not in str(err.value)
    assert gw.puts == []


def test_no_value_in_progress_output():
    svc, gw, messages = build()
    gw.put("/app/c", "old-secret-text", KEY)
    svc.create([spec("a")], env(A="the-secret-text"))
    svc.update([spec("c")], env(C="newer-secret-text"))
    svc.delete([spec("a")])
    assert messages
    joined = "\n".join(messages)
    for text in ("the-secret-text", "old-secret-text", "newer-secret-text"):
        assert text not in joined
    assert "/app/a" in joined


def test_write_failure_reports_written_paths_without_values():
    svc, gw, _ = build()
    real_put = gw.put

    def flaky(name, value, kms_key_arn):
        if name == "/app/b":
            raise ConfigurationError("cannot write parameter /app/b: Throttling")
        return real_put(name, value, kms_key_arn)

    gw.put = flaky
    with pytest.raises(LambwrightError) as err:
        svc.create([spec("a"), spec("b"), spec("c")], env(A="v-a", B="v-b", C="v-c"))
    text = str(err.value)
    assert "/app/a" in text
    assert "/app/b" in text
    assert "/app/c" not in text.split("failed", maxsplit=1)[0]
    assert "v-a" not in text
    assert not isinstance(err.value, ConfigurationError)


def test_delete_returns_paths():
    svc, gw, _ = build()
    gw.put("/app/a", "1", KEY)
    gw.put("/app/shared", "2", KEY)
    shared = spec("shared", scope="project", path="/app/shared")
    deleted = svc.delete([spec("a"), shared, shared, spec("gone")])
    assert deleted == ["/app/a", "/app/shared"]
    assert gw.get("/app/a") is None
    assert gw.get("/app/shared") is None


def test_values_can_come_per_path():
    svc, gw, _ = build()
    a = spec("t", path="/app/a/T", env_key="T")
    b = spec("t", path="/app/b/T", env_key="T")
    svc.create([a, b], {"/app/a/T": env(T="value-a"), "/app/b/T": env(T="value-b")})
    assert gw.get("/app/a/T").value == "value-a"
    assert gw.get("/app/b/T").value == "value-b"


def test_per_path_values_missing_a_path_is_a_configuration_error():
    svc, _, _ = build()
    with pytest.raises(ConfigurationError, match="/app/a/T"):
        svc.diff([spec("t", path="/app/a/T", env_key="T")], {})


def test_show_returns_versions_and_never_values():
    svc, gw, _ = build()
    gw.put("/app/a", "first-value", KEY)
    gw.put("/app/a", "second-value", KEY)
    stored = svc.show([spec("a"), spec("b"), spec("a")])
    assert [(s.path, s.version) for s in stored] == [("/app/a", 2), ("/app/b", None)]
    assert "second-value" not in repr(stored)
    assert not hasattr(stored[0], "value")
