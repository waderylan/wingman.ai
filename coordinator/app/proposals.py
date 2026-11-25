"""Checks proposal terms against organizer request bounds and prior numeric trials."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from schemas.proposals import aware_time as _aware, domains, term_errors
from schemas.requests import compare_bound, domain_errors, request_duration, request_errors, request_window


def bound_errors(domain: dict, request: dict, terms: dict) -> list[str]:
    """Checks terms against the request: inside the window with the requested length, fixed values unchanged,
    choices and their prices from the organizer's lists, and caps met."""
    errors = term_errors(domain["proposal_fields"], terms)
    if errors:
        return errors
    values = request["values"]
    roles = {f.get("role"): f["name"] for f in domain["proposal_fields"] if f.get("role")}
    window = request_window(domain, values)
    if window and {"window_start", "window_end"} <= roles.keys():
        start, end = _aware(terms[roles["window_start"]]), _aware(terms[roles["window_end"]])
        if start < window[0] or end > window[1]:
            errors.append("start and end: must lie within the requested earliest and latest times")
        duration = request_duration(domain, values)
        if duration:
            unit, amount = duration
            zone = ZoneInfo(request["timezone"])
            if unit == "minutes" and end - start != timedelta(minutes=amount):
                errors.append(f"end: must be exactly {amount} minutes after start")
            if unit == "nights" and (end.astimezone(zone).date() - start.astimezone(zone).date()).days != amount:
                errors.append(f"end: must be {amount} nights after start")
    for rf in domain["request_fields"]:
        value = values.get(rf["name"])
        if rf.get("sets") and rf["name"] in values and terms.get(rf["sets"]) != value:
            errors.append(f"{rf['sets']}: must be {value!r} as requested")
        if rf["type"] == "list" and value:
            chosen = terms.get(rf["choices_for"])
            options = [c["value"] if isinstance(c, dict) else c for c in value]
            if chosen not in options:
                errors.append(f"{rf['choices_for']}: must be one of {options}")
            elif rf.get("prices"):
                price = next(c["price"] for c in value if c["value"] == chosen)
                if terms.get(rf["prices"]) != price:
                    errors.append(f"{rf['prices']}: must be {price} for {chosen}")
        cap = rf.get("constrains")
        if cap and value is not None and terms.get(cap["field"]) is not None \
                and not compare_bound(terms.get(cap["field"]), cap["op"], value):
            errors.append(f"{cap['field']}: must be {cap['op']} {value}")
    return errors


def numeric_variant_errors(fields: list[dict], tried: list[dict], terms: dict) -> list[str]:
    """Refuses terms that would show members a third value of one number among otherwise identical terms; the
    representatives' probing limit refuses a fourth, which would surface as a failed delivery."""
    errors = []
    for name in (f["name"] for f in fields if f["type"] == "number"):
        others = {k: v for k, v in terms.items() if k != name}
        seen = {t.get(name) for t in tried if {k: v for k, v in t.items() if k != name} == others}
        if terms.get(name) not in seen and len(seen) >= 2:
            errors.append(f"{name}: two other values were already tried with otherwise identical terms")
    return errors
