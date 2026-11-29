"""Validate complete proposal terms against trusted domain configuration."""

import json
import math
from datetime import datetime
from functools import cache
from pathlib import Path


@cache
def domains() -> dict[str, dict]:
    folder = Path(__file__).resolve().parents[1] / "domains"
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in folder.glob("*.json")}


def is_number(value, field: dict) -> bool:
    return (not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
            and field.get("minimum", float("-inf")) <= value <= field.get("maximum", float("inf")))


def aware_time(value) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return parsed if parsed and parsed.tzinfo else None


def same_value(field: dict, left, right) -> bool:
    """Compare actual instants for datetime fields and exact values otherwise."""
    if field.get("type") == "datetime":
        parsed = aware_time(left)
        return parsed is not None and parsed == aware_time(right)
    return left == right


def unknown_money_fields(fields: list[dict], terms: dict) -> list[str]:
    """Explicit unknown amounts remain distinct from zero and from omitted terms."""
    return [f["name"] for f in fields if f["type"] == "number" and f.get("unit") == "usd"
            and f["name"] in terms and terms[f["name"]] is None]


def term_errors(fields: list[dict], terms: dict) -> list[str]:
    errors = []
    names = {f["name"] for f in fields}
    unknown = set(unknown_money_fields(fields, terms))
    errors += [f"{key}: not a declared field" for key in terms if key not in names]
    for field in fields:
        name, kind = field["name"], field["type"]
        value = terms.get(name)
        if name in unknown:
            continue
        if value is None:
            errors.append(f"{name}: missing")
        elif kind == "number" and not is_number(value, field):
            errors.append(f"{name}: must be a number within the declared bounds")
        elif kind == "enum" and value not in field["values"]:
            errors.append(f"{name}: must be one of {field['values']}")
        elif kind == "string" and not (isinstance(value, str) and 0 < len(value) <= 200):
            errors.append(f"{name}: must be text of 1-200 characters")
        elif kind == "datetime" and aware_time(value) is None:
            errors.append(f"{name}: must be an ISO 8601 date-time with an offset")
    roles = {f.get("role"): f["name"] for f in fields if f.get("role")}
    if not errors and {"window_start", "window_end"} <= roles.keys():
        if aware_time(terms[roles["window_end"]]) <= aware_time(terms[roles["window_start"]]):
            errors.append(f"{roles['window_end']}: must be after {roles['window_start']}")
    return errors


def proposal_errors(domain: str, fields: list[dict], terms: dict) -> list[str]:
    trusted = domains().get(domain)
    if trusted is None or fields != trusted["proposal_fields"]:
        return ["proposal fields do not match the group's type"]
    return term_errors(trusted["proposal_fields"], terms)
