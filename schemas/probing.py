"""Bound numeric probing independently of generated descriptive wording."""

from datetime import timedelta

from schemas.proposals import amount_key, without_amount

MAX_NUMERIC_VALUES = 3
MAX_REQUESTS_PER_HOUR = 30
MAX_AVAILABILITY_WINDOW = timedelta(days=14)  # the longest span of busy times one availability answer covers


def numeric_probe_field(fields: list[dict], terms: dict, previous: list[dict]) -> str | None:
    generated = {f["name"] for f in fields if f.get("generated")}
    for field in (f["name"] for f in fields if f["type"] == "number"):
        other_terms = without_amount(fields, terms, field, generated)
        values = {amount_key(fields, p, field) for p in previous if without_amount(fields, p, field, generated) == other_terms}
        if amount_key(fields, terms, field) not in values and len(values) >= MAX_NUMERIC_VALUES:
            return field
    return None
