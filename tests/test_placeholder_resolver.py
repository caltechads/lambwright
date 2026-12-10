"""PlaceholderResolver: typed and text placeholders with provenance."""

from __future__ import annotations

import pytest

from lambwright.exc import ConfigurationError
from lambwright.services.lookups import LookupValues, Output
from lambwright.services.placeholders import PlaceholderResolver, replace_text

_ELEMENT = "an element of a list must be a single value"


def _state(**outputs: object) -> LookupValues:
    sensitive = {k for k in outputs if k.startswith("s_")}
    return LookupValues(
        {k: k for k in outputs},
        {k: Output(v, sensitive=k in sensitive) for k, v in outputs.items()},
    )


def _fill(node: object, state: LookupValues | None = None, **values: str) -> object:
    return PlaceholderResolver(state).fill(node, "f", values)


def test_replace_text_fills_values() -> None:
    assert replace_text("a-${x}", {"x": "1"}) == "a-1"


def test_whole_list_stays_typed_with_text_leaves() -> None:
    state = _state(subnets=["a", 2, True])
    assert _fill("${terraform.subnets}", state) == ["a", "2", "true"]


def test_whole_map_stays_typed_with_text_leaves() -> None:
    state = _state(tags={"k": 1, "n": {"x": 2.5}})
    assert _fill("${terraform.tags}", state) == {"k": "1", "n": {"x": "2.5"}}


def test_whole_null_stays_none() -> None:
    assert _fill("${terraform.o}", _state(o=None)) is None


def test_scalar_whole_value_is_text() -> None:
    assert _fill("${terraform.n}", _state(n=5)) == "5"


def test_null_leaf_names_output_and_key() -> None:
    with pytest.raises(ConfigurationError, match=r"terraform\.tags.*null value at b"):
        _fill("${terraform.tags}", _state(tags={"a": "x", "b": None}))


def test_list_inside_text_names_output_and_path() -> None:
    with pytest.raises(ConfigurationError) as err:
        _fill(
            {"k": "x-${terraform.l}"},
            _state(l=["a"]),
        )
    assert "terraform.l" in str(err.value)
    assert "f.k" in str(err.value)


def test_list_element_that_is_list_map_or_null_is_refused() -> None:
    for out in (["a"], {"a": "b"}, None):
        with pytest.raises(ConfigurationError, match=_ELEMENT):
            _fill(["${terraform.o}"], _state(o=out))


def test_list_element_scalar_is_text() -> None:
    assert _fill(["${terraform.o}", "x"], _state(o=3)) == ["3", "x"]


def test_env_with_commas_stays_text() -> None:
    assert _fill("${env.X}", None, **{"env.X": "a,b"}) == "a,b"


def test_substituted_value_not_expanded_again() -> None:
    assert _fill("${x}", None, x="${y}", y="boom") == "${y}"


def test_lambwright_placeholder_is_text() -> None:
    assert (
        _fill("${lambwright.environment}", None, **{"lambwright.environment": "dev"})
        == "dev"
    )


def test_keys_are_never_touched() -> None:
    assert _fill({"${x}": "${x}"}, None, x="1") == {"${x}": "1"}


def test_no_terraform_block_raises() -> None:
    with pytest.raises(ConfigurationError, match="no terraform block declared"):
        _fill("${terraform.X}", None)


def test_sensitive_values_never_in_messages() -> None:
    state = _state(s_tok=["hunter2secret"])
    with pytest.raises(ConfigurationError) as err:
        _fill("pre-${terraform.s_tok}", state)
    assert "hunter2secret" not in str(err.value)


def test_provenance_records_path_and_first_placeholder() -> None:
    r = PlaceholderResolver(None)
    r.fill({"a": ["${x}-${y}"], "b": "plain"}, "f", {"x": "1", "y": "2"})
    assert r.provenance == {"f.a[0]": "${x}"}
