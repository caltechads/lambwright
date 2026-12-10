"""Terraform Lookups against a fake state gateway."""

import json

import pytest

from lambwright.exc import ConfigurationError
from lambwright.models.config import TerraformConfig
from lambwright.services.lookups import (
    LookupReader,
    LookupValues,
    Lookups,
    Output,
    TerraformLookups,
    statefile_location,
)
from lambwright.services.validate_service import RecordingLookups, _SkippedLookups
from tests.fakes import FakeStateGateway

REPL = {"lambwright.environment": "prod", "lambwright.project": "p"}


def lookups(outputs, declared, gw=None):
    cfg = TerraformConfig(
        statefile="s3://bkt/${lambwright.environment}/tf.tfstate", lookups=declared
    )
    gw = gw or FakeStateGateway(outputs)
    return TerraformLookups(cfg, gw).load(REPL), gw


def test_location_replaces_lambwright_environment_in_url():
    assert statefile_location("s3://b/${lambwright.environment}/s", REPL) == (
        "b",
        "prod/s",
    )


def test_location_rejects_brace_environment_form():
    with pytest.raises(ConfigurationError, match="environment"):
        statefile_location("s3://b/{environment}/s", REPL)


def test_location_rejects_non_s3_and_unknown_placeholder():
    with pytest.raises(ConfigurationError):
        statefile_location("https://b/k", REPL)
    with pytest.raises(ConfigurationError, match="foo"):
        statefile_location("s3://b/${foo}/k", REPL)


def test_get_returns_declared_output():
    v, _ = lookups({"o": {"value": "x", "sensitive": False}}, {"A": "o"})
    assert v.get("A") == "x"


def test_undeclared_lookup_lists_declared_names():
    v, _ = lookups({}, {"A": "o", "B": "p"})
    with pytest.raises(ConfigurationError, match="A, B"):
        v.get("C")


def test_declared_output_missing_from_state_errors_only_when_got():
    v, _ = lookups({}, {"A": "o"})
    with pytest.raises(ConfigurationError, match="'o'"):
        v.get("A")


def test_list_output_declared_but_unreferenced_is_fine():
    v, _ = lookups({"o": {"value": [1], "sensitive": False}}, {"A": "o"})
    assert v.declared == {"A": "o"}


def test_list_output_referenced_errors_naming_output():
    v, _ = lookups({"o": {"value": [1], "sensitive": False}}, {"A": "o"})
    with pytest.raises(ConfigurationError, match="'o'"):
        v.get("A")


def test_number_and_bool_become_text():
    v, _ = lookups(
        {
            "n": {"value": 3, "sensitive": False},
            "b": {"value": True, "sensitive": False},
        },
        {"N": "n", "B": "b"},
    )
    assert (v.get("N"), v.get("B")) == ("3", "true")


def test_sensitive_output_redacted_inside_longer_text():
    v, _ = lookups({"o": {"value": "hunter2", "sensitive": True}}, {"A": "o"})
    assert v.redact("pw=hunter2!") == "pw=***!"


def test_only_declared_outputs_kept():
    v, _ = lookups(
        {
            "o": {"value": "1", "sensitive": False},
            "z": {"value": "2", "sensitive": True},
        },
        {"A": "o"},
    )
    assert set(v.outputs) == {"o"}


def test_load_makes_one_gateway_call():
    v, gw = lookups({"o": {"value": "x", "sensitive": False}}, {"A": "o"})
    v.get("A")
    assert gw.calls == [("bkt", "prod/tf.tfstate", None, None)]


@pytest.mark.parametrize("url", ["s3://bkt", "s3://bkt/"])
def test_location_rejects_url_without_key(url):
    with pytest.raises(ConfigurationError):
        statefile_location(url, REPL)


def test_repr_never_shows_sensitive_value():
    v, _ = lookups({"o": {"value": "SENTINEL-9f3", "sensitive": True}}, {"A": "o"})
    assert "SENTINEL-9f3" not in repr(v)
    assert "SENTINEL-9f3" not in repr(v.outputs["o"])


def test_redact_masks_sensitive_numeric_output():
    v, _ = lookups({"o": {"value": 12345, "sensitive": True}}, {"A": "o"})
    assert v.get("A") == "12345"
    assert v.redact("port=12345") == "port=***"


#: A value whose repr and JSON forms differ from the raw text.
ESCAPABLE = 's3cr3t"q\\uote ünï\ncode'


@pytest.mark.parametrize(
    "render",
    [
        lambda t: t,
        lambda t: f"bad {t!r} value",
        lambda t: repr({"k": [t]}),
        lambda t: json.dumps({"k": t}),
        lambda t: json.dumps({"k": t}, ensure_ascii=False),
    ],
    ids=["raw", "repr", "nested-repr", "json", "json-unicode"],
)
def test_redact_masks_escaped_forms_of_a_sensitive_value(render):
    v, _ = lookups({"o": {"value": ESCAPABLE, "sensitive": True}}, {"A": "o"})
    rendered = render(ESCAPABLE)
    masked = v.redact(rendered)
    assert "***" in masked
    assert "s3cr3t" not in masked
    assert "code" not in masked


def test_redact_leaves_escaped_forms_of_non_sensitive_values():
    v, _ = lookups({"o": {"value": ESCAPABLE, "sensitive": False}}, {"A": "o"})
    rendered = json.dumps({"k": ESCAPABLE})
    assert v.redact(rendered) == rendered


def test_recording_and_terraform_lookups_satisfy_the_protocol() -> None:
    cfg = TerraformConfig(statefile="s3://bkt/tf.tfstate", lookups={})
    real = TerraformLookups(cfg, FakeStateGateway({}))
    # mypy checks these assignments; at runtime they just have to work.
    a: Lookups = real
    b: Lookups = RecordingLookups(real)
    c: Lookups = _SkippedLookups()
    reader: LookupReader = c.load(REPL)
    assert (a, b) and reader.redact("x") == "x"


def test_get_typed_returns_list_and_none():
    v, _ = lookups(
        {
            "l": {"value": ["a", 1], "sensitive": False},
            "z": {"value": None, "sensitive": False},
            "s": {"value": "x", "sensitive": False},
        },
        {"L": "l", "Z": "z", "S": "s"},
    )
    assert v.get_typed("L") == ["a", 1]
    assert v.get_typed("Z") is None
    assert v.get_typed("S") == "x"


def test_get_typed_undeclared_errors_like_get():
    v, _ = lookups({}, {"A": "o"})
    with pytest.raises(ConfigurationError, match="declared: A"):
        v.get_typed("C")


def test_missing_output_lists_available_names_closest_first_never_values():
    state = {
        "zzz": {"value": "VAL-zzz", "sensitive": True},
        "db_hostname": {"value": "VAL-host", "sensitive": False},
        "db_host": {"value": "VAL-h", "sensitive": False},
    }
    v, _ = lookups(state, {"A": "db_hos"})
    assert v.available == {"zzz", "db_hostname", "db_host"}
    assert set(v.outputs) == set()
    with pytest.raises(ConfigurationError) as err:
        v.get_typed("A")
    text = str(err.value)
    assert "VAL-" not in text
    assert text.endswith("available: db_host, db_hostname, zzz")


def test_available_lists_at_most_five_names():
    state = {f"o{i}": {"value": "v", "sensitive": False} for i in range(9)}
    v, _ = lookups(state, {"A": "missing"})
    with pytest.raises(ConfigurationError) as err:
        v.get("A")
    listed = str(err.value).split("available:")[1]
    assert len([p for p in listed.split(",") if p.strip()]) <= 5


def test_lookup_values_builds_without_available():
    v = LookupValues({"A": "o"}, {"o": Output("x", sensitive=False)})
    assert v.available == frozenset()
    assert v.get("A") == "x"


def test_skipped_lookups_get_typed_returns_standin_text():
    s = _SkippedLookups()
    assert s.get_typed("X") == "<terraform.X>"
    assert s.names == {"X"}


SENSITIVE_MAP = {"DB": "p@ss", "PORT": 5432, "N": 7, "ON": True}


@pytest.mark.parametrize(
    "render",
    [
        lambda t: f"x {t} y",
        lambda t: repr(t),
        lambda t: json.dumps(t),
    ],
    ids=["text", "repr", "json"],
)
def test_sensitive_map_leaves_masked_keys_bools_short_numbers_kept(render):
    v, _ = lookups({"o": {"value": SENSITIVE_MAP, "sensitive": True}}, {"A": "o"})
    masked = v.redact(render("p@ss 5432 7"))
    assert "p@ss" not in masked
    assert "5432" not in masked
    assert "7" in masked
    whole = v.redact(render(str(SENSITIVE_MAP)))
    assert "p@ss" not in whole
    assert "5432" not in whole
    assert "'DB'" in whole
    assert "True" in whole


def test_sensitive_map_json_dump_masks_leaves_keeps_keys():
    v, _ = lookups({"o": {"value": SENSITIVE_MAP, "sensitive": True}}, {"A": "o"})
    out = v.redact(json.dumps(SENSITIVE_MAP))
    assert out == '{"DB": "***", "PORT": ***, "N": 7, "ON": true}'


def test_sensitive_list_of_number_masked():
    v, _ = lookups({"o": {"value": [5432], "sensitive": True}}, {"A": "o"})
    assert v.redact("port 5432") == "port ***"


def test_sensitive_nested_leaves_masked_with_escapes():
    value = {"a": [{"b": ESCAPABLE}]}
    v, _ = lookups({"o": {"value": value, "sensitive": True}}, {"A": "o"})
    for rendered in (json.dumps(value), repr(value)):
        assert "s3cr3t" not in v.redact(rendered)


def test_non_sensitive_map_not_masked():
    v, _ = lookups({"o": {"value": {"DB": "p@ss"}, "sensitive": False}}, {"A": "o"})
    assert v.redact("p@ss") == "p@ss"
