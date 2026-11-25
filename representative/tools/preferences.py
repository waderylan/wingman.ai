"""Agent-local preferences store: {"revision": n, "preferences": [...]} in one JSON file per copy.

Each preference follows schemas/persona-preferences.schema.json. A checkable rule names a group type
(`domain`) and one of that type's proposal fields, so a rule about study-session fees can never be
filed under a trip's cost. A write names the revision it was based on and is rejected if the store
changed since.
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


def _field(preference: dict, domains: dict[str, dict]) -> dict | None:
    domain = domains.get(preference.get("domain"))
    return next((f for f in domain["proposal_fields"] if f["name"] == preference.get("field")), None) if domain else None


def normalize_value(preference: dict, domains: dict[str, dict]) -> dict:
    """Reads a numeric text value such as "300" as a number when the preference's field is numeric."""
    field = _field(preference, domains)
    value = preference.get("value")
    if field is None or field["type"] != "number" or not isinstance(value, str):
        return preference
    try:
        number = float(value)
    except ValueError:
        return preference
    return {**preference, "value": int(number) if number.is_integer() else number}


def check_against_fields(preference: dict, domains: dict[str, dict]) -> str | None:
    """Why a preference cannot be stored for its group type, or None if it can."""
    if preference.get("domain") is not None and preference["domain"] not in domains:
        return f"domain must be one of {sorted(domains)}"
    if "field" not in preference:
        return None
    if "domain" not in preference:
        return "a rule on a field needs the group type (domain) it applies to"
    field = _field(preference, domains)
    if field is None or field["type"] not in OPS_BY_TYPE:
        usable = [f["name"] for f in domains[preference["domain"]]["proposal_fields"] if f["type"] in OPS_BY_TYPE]
        return f"field for {preference['domain']} must be one of {usable}"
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


def applies(preference: dict, domain: str | None) -> bool:
    """A preference without a group type applies to every group; one with a type, only to groups of that type."""
    return domain is None or preference.get("domain") in (None, domain)


def current(store: dict, preference_id: str) -> dict | None:
    return next((p for p in store["preferences"] if p["id"] == preference_id), None)


def updated_list(store: dict, preference: dict | None, domains: dict[str, dict], remove: str | None = None) -> list[dict]:
    """The preferences with this one added or replacing the one with the same id (or with `remove` taken out);
    raises if invalid."""
    if preference is None:
        return [p for p in store["preferences"] if p["id"] != remove]
    updated = [preference if p["id"] == preference["id"] else p for p in store["preferences"]]
    if preference not in updated:
        updated.append(preference)
    errors = validation_errors("persona-preferences.schema.json", updated)
    problem = check_against_fields(preference, domains)
    if errors or problem:
        raise PreferenceError("; ".join(errors + ([problem] if problem else [])))
    return updated


def save(path: Path, preference: dict | None, based_on_revision: int, domains: dict[str, dict],
         remove: str | None = None) -> dict:
    """Adds the preference, replaces the one with the same id, or removes `remove`. Returns the new store."""
    store = load(path)
    if based_on_revision != store["revision"]:
        raise PreferenceError(f"preferences changed since revision {based_on_revision}; "
                              f"the current revision is {store['revision']}")
    new = {"revision": store["revision"] + 1, "preferences": updated_list(store, preference, domains, remove)}
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(new, indent=2), encoding="utf-8")
    os.replace(temp, path)
    return new
