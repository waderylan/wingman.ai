"""Deterministic checks of proposal terms against the group's declared proposal fields."""

from datetime import datetime


def term_errors(fields: list[dict], terms: dict) -> list[str]:
    errors = []
    names = {f["name"] for f in fields}
    errors += [f"{key}: not a declared field" for key in terms if key not in names]
    for f in fields:
        value = terms.get(f["name"])
        if value is None:
            errors.append(f"{f['name']}: missing")
        elif f["type"] == "number" and (isinstance(value, bool) or not isinstance(value, (int, float))
                                        or value < f.get("minimum", float("-inf"))):
            errors.append(f"{f['name']}: must be a number of at least {f.get('minimum')}")
        elif f["type"] == "enum" and value not in f["values"]:
            errors.append(f"{f['name']}: must be one of {f['values']}")
        elif f["type"] == "string" and not (isinstance(value, str) and 0 < len(value) <= 200):
            errors.append(f"{f['name']}: must be text of 1-200 characters")
        elif f["type"] == "datetime" and not _is_aware_datetime(value):
            errors.append(f"{f['name']}: must be an ISO 8601 date-time with an offset")
    roles = {f.get("role"): f["name"] for f in fields if f.get("role")}
    if not errors and {"window_start", "window_end"} <= roles.keys():
        if datetime.fromisoformat(terms[roles["window_end"]]) <= datetime.fromisoformat(terms[roles["window_start"]]):
            errors.append(f"{roles['window_end']}: must be after {roles['window_start']}")
    return errors


def _is_aware_datetime(value) -> bool:
    try:
        return isinstance(value, str) and datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False
