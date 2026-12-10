"""The models are split by what they describe; the old import path still works."""

from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest

import lambwright
from lambwright.models import config

_LAYOUT = {
    "lambwright.models.environments": ["EnvironmentSpec"],
    "lambwright.models.secrets": [
        "SecretEntry",
        "SecretsBlock",
        "SecretSpec",
        "_no_secrets",
    ],
    "lambwright.models.functions": [
        "FunctionOverride",
        "FunctionConfig",
        "FunctionSpec",
    ],
    "lambwright.models.terraform": ["TerraformConfig"],
    "lambwright.models.validators": ["_string_to_list"],
}


@pytest.mark.parametrize(
    ("module", "name"),
    [(m, n) for m, names in _LAYOUT.items() for n in names],
)
def test_old_names_are_the_same_objects(module: str, name: str) -> None:
    new = getattr(importlib.import_module(module), name)
    assert getattr(config, name) is new


def test_no_basemodel_outside_models() -> None:
    root = Path(lambwright.__file__).parent
    pattern = re.compile(r"\(\s*(pydantic\.)?BaseModel\s*\)")
    offenders = [
        str(p)
        for p in root.rglob("*.py")
        if "models" not in p.relative_to(root).parts[:1]
        and pattern.search(p.read_text())
    ]
    assert offenders == []
