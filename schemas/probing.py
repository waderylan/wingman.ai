"""Bound numeric probing independently of generated descriptive wording."""

from datetime import timedelta

MAX_NUMERIC_VALUES = 3
MAX_REQUESTS_PER_HOUR = 30
MAX_AVAILABILITY_WINDOW = timedelta(days=14)  # the longest span of busy times one availability answer covers


def numeric_probe_field(fields: list[dict], terms: dict, previous: list[dict]) -> str | None:
    generated = {f["name"] for f in fields if f.get("generated")}
    for field in (f["name"] for f in fields if f["type"] == "number"):
        ignored = generated | {field}
        other_terms = {k: v for k, v in terms.items() if k not in ignored}
        values = {p.get(field) for p in previous if {k: v for k, v in p.items() if k not in ignored} == other_terms}
        if terms.get(field) not in values and len(values) >= MAX_NUMERIC_VALUES:
            return field
    return None
