"""Checks proposal terms against organizer request bounds and prior numeric trials."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from schemas.proposals import (aware_time as _aware, amount_key, bound_value, domains, field_applies, free_fields,
                              term_errors, without_amount)
from schemas.requests import choice_price, compare_bound, domain_errors, request_duration, request_errors, request_window


def amount_supplied(domain: dict, values: dict, name: str) -> bool:
    """Whether the request gives an amount for this proposal field: a set value, a choice list, or choice prices."""
    return any((rf.get("sets") == name and values.get(rf["name"]) is not None)
               or (rf.get("choices_for") == name and values.get(rf["name"]))
               or (rf.get("prices") == name and values.get(rf["name"])) for rf in domain["request_fields"])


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
            if not (rf.get("unit") == "usd" and value is None):
                errors.append(f"{rf['sets']}: must be {value!r} as requested")
        if rf["type"] == "list" and value:
            chosen = terms.get(rf["choices_for"])
            options = [c["value"] if isinstance(c, dict) else c for c in value]
            if chosen not in options:
                errors.append(f"{rf['choices_for']}: must be one of {options}")
            elif rf.get("prices"):
                price = choice_price(domain, values, rf, next(c for c in value if c["value"] == chosen))
                money = next(f for f in domain["proposal_fields"] if f["name"] == rf["prices"])
                if not field_applies(money, terms):
                    if price is not None and price > 0:
                        errors.append(f"{rf['choices_for']}: requires spending outside the declared scope")
                elif terms.get(rf["prices"]) != price:
                    errors.append(f"{rf['prices']}: must be {price} for {chosen}")
        cap = rf.get("constrains")
        compared = bound_value(domain["proposal_fields"], terms, cap["field"], cap["op"]) if cap else None
        if cap and value is not None and compared is not None and not compare_bound(compared, cap["op"], value):
            errors.append(f"{cap['field']}: must be {cap['op']} {value}"
                          + (" at the far end of its estimate" if terms.get(cap["field"]) is None else ""))
    for field in domain["proposal_fields"]:
        name = field["name"]
        supplied = amount_supplied(domain, values, name)
        if field.get("required") is False and name in terms and not supplied and not field.get("generated") \
                and field["type"] != "estimates":
            errors.append(f"{name}: not included in the request")
        if field.get("unit") == "usd" and terms.get(name) is not None and not supplied \
                and name not in free_fields(domain["proposal_fields"], terms):
            errors.append(f"{name}: no supplied or sourced amount")
    return errors


def numeric_variant_errors(fields: list[dict], tried: list[dict], terms: dict) -> list[str]:
    """Refuses terms that would show members a third value of one number among otherwise identical terms; the
    representatives' probing limit refuses a fourth, which would surface as a failed delivery."""
    errors = []
    descriptive = {f["name"] for f in fields if f.get("generated")}
    for name in (f["name"] for f in fields if f["type"] == "number"):
        others = without_amount(fields, terms, name, descriptive)
        seen = {amount_key(fields, t, name) for t in tried if without_amount(fields, t, name, descriptive) == others}
        if amount_key(fields, terms, name) not in seen and len(seen) >= 2:
            errors.append(f"{name}: two other values were already tried with otherwise identical terms")
    return errors
