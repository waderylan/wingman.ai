"""Agent-local preferences store: {"revision": n, "preferences": [...]} in one JSON file per copy.

Each preference follows schemas/persona-preferences.schema.json. A write names the revision it
was based on and is rejected if the store changed since.
"""

import json
import os
from pathlib import Path

from representative.schemas import validation_errors

OPS_BY_TYPE = {"number": ("<=", "<", ">=", ">", "==", "!="), "enum": ("==", "!=", "in", "not_in"),
               "string": ("==", "!=", "in", "not_in")}


class PreferenceError(Exception):
    pass


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def normalize_value(preference: dict, fields: list[dict]) -> dict:
    """Reads a numeric text value such as "300" as a number when the preference's field is numeric."""
    field = next((f for f in fields if f["name"] == preference.get("field")), None)
    value = preference.get("value")
    if field is None or field["type"] != "number" or not isinstance(value, str):
        return preference
    try:
        number = float(value)
    except ValueError:
        return preference
    return {**preference, "value": int(number) if number.is_integer() else number}


def check_against_fields(preference: dict, fields: list[dict]) -> str | None:
    """Why a structured preference cannot be checked against these proposal fields, or None if it can."""
    if "field" not in preference:
        return None
    field = next((f for f in fields if f["name"] == preference["field"]), None)
    if field is None or field["type"] not in OPS_BY_TYPE:
        usable = [f["name"] for f in fields if f["type"] in OPS_BY_TYPE]
        return f"field must be one of {usable}"
    if preference["op"] not in OPS_BY_TYPE[field["type"]]:
        return f"op for {field['name']} must be one of {list(OPS_BY_TYPE[field['type']])}"
    values = preference["value"] if preference["op"] in ("in", "not_in") else [preference["value"]]
    if not isinstance(values, list) or not values:
        return "value must be a non-empty list for in and not_in"
    for value in values:
        if field["type"] == "number" and (isinstance(value, bool) or not isinstance(value, (int, float))):
            return f"value for {field['name']} must be a number"
        if field["type"] == "enum" and value not in field["values"]:
            return f"value for {field['name']} must be among {field['values']}"
        if field["type"] == "string" and not isinstance(value, str):
            return f"value for {field['name']} must be text"
    return None


def current(store: dict, preference_id: str) -> dict | None:
    return next((p for p in store["preferences"] if p["id"] == preference_id), None)


def updated_list(store: dict, preference: dict, fields: list[dict]) -> list[dict]:
    """The preferences with this one added or replacing the one with the same id; raises if invalid."""
    updated = [preference if p["id"] == preference["id"] else p for p in store["preferences"]]
    if preference not in updated:
        updated.append(preference)
    errors = validation_errors("persona-preferences.schema.json", updated)
    problem = check_against_fields(preference, fields)
    if errors or problem:
        raise PreferenceError("; ".join(errors + ([problem] if problem else [])))
    return updated


def save(path: Path, preference: dict, based_on_revision: int, fields: list[dict]) -> dict:
    """Adds the preference, or replaces the one with the same id. Returns the new store."""
    store = load(path)
    if based_on_revision != store["revision"]:
        raise PreferenceError(f"preferences changed since revision {based_on_revision}; "
                              f"the current revision is {store['revision']}")
    new = {"revision": store["revision"] + 1, "preferences": updated_list(store, preference, fields)}
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(new, indent=2), encoding="utf-8")
    os.replace(temp, path)
    return new
