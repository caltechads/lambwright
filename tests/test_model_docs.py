"""Every field of every model in ``lambwright.models`` carries a description."""

from __future__ import annotations

import importlib
import inspect
import pkgutil

from pydantic import BaseModel

import lambwright.models


def _models() -> list[type[BaseModel]]:
    """
    Collect the models defined in ``lambwright.models`` submodules.

    Returns:
        Each ``BaseModel`` subclass defined (not imported) there.

    """
    found: dict[str, type[BaseModel]] = {}
    for info in pkgutil.iter_modules(lambwright.models.__path__):
        module = importlib.import_module(f"lambwright.models.{info.name}")
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if issubclass(cls, BaseModel) and cls.__module__ == module.__name__:
                found[f"{cls.__module__}.{cls.__qualname__}"] = cls
    return list(found.values())


def test_every_model_field_has_a_description() -> None:
    """Each model field has a non-empty ``description``."""
    missing = [
        f"{cls.__module__}.{cls.__qualname__}.{name}"
        for cls in _models()
        for name, field in cls.model_fields.items()
        if not (field.description or "").strip()
    ]
    assert not missing, "fields without a description:\n" + "\n".join(missing)
