"""Loads the shared JSON Schemas in schemas/ and validates documents against them."""

import json
from functools import cache
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schemas"


@cache
def _schemas() -> dict[str, dict]:
    return {p.name: json.loads(p.read_text(encoding="utf-8")) for p in SCHEMA_DIR.rglob("*.schema.json")}


@cache
def _registry() -> Registry:
    """Resolve cross-schema references from the same loaded schema set."""
    return Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in _schemas().values())


def schema(name: str) -> dict:
    """Return a shared schema by filename."""
    return _schemas()[name]


def validation_errors(name: str, document) -> list[str]:
    """Return readable instance paths and messages for every schema violation."""
    validator = Draft202012Validator(schema(name), registry=_registry())
    return [f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}" for e in validator.iter_errors(document)]
