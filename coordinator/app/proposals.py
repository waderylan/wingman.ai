"""Deterministic checks: proposal terms against the declared fields, a group request against its domain's
request fields, and terms against the bounds that request sets. Domains come from domains/*.json."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from schemas.proposals import aware_time as _aware, domains, is_number as _is_number, term_errors

MAX_WINDOW = timedelta(days=14)
MAX_CHOICES = 20


def domain_errors(domain: dict) -> list[str]:
    """A domain is usable only if every text and number term comes from the request, so the planner chooses
    only times and enum values."""
    covered = set()
    for rf in domain["request_fields"]:
        covered |= {rf.get("sets"), rf.get("choices_for"), rf.get("prices")}
    return [f"{f['name']}: not set by any request field" for f in domain["proposal_fields"]
            if f["type"] in ("string", "number") and f["name"] not in covered]


def request_errors(domain: dict, request: dict) -> list[str]:
    """Checks request values against the domain's request fields; the JSON Schema is checked first by the caller."""
    errors = []
    values = request["values"]
    by_name = {f["name"]: f for f in domain["proposal_fields"]}
    known = {f["name"] for f in domain["request_fields"]}
    errors += [f"{key}: not a request field of {domain['id']}" for key in values if key not in known]
    try:
        ZoneInfo(request["timezone"])
    except (ZoneInfoNotFoundError, ValueError):
        errors.append("timezone: not an IANA timezone")
    for rf in domain["request_fields"]:
        value = values.get(rf["name"])
        if value is None or value == []:
            if rf.get("required"):
                errors.append(f"{rf['name']}: required")
            continue
        if rf["type"] == "number" and not (_is_number(value, rf) and value <= rf.get("maximum", float("inf"))):
            errors.append(f"{rf['name']}: must be a number from {rf.get('minimum', 0)} to {rf.get('maximum', 'any')}")
        elif rf["type"] == "string" and not (isinstance(value, str) and 0 < len(value.strip()) <= 200):
            errors.append(f"{rf['name']}: must be text of 1-200 characters")
        elif rf["type"] == "datetime" and _aware(value) is None:
            errors.append(f"{rf['name']}: must be an ISO 8601 date-time with an offset")
        elif rf["type"] == "list":
            errors += _list_errors(rf, value, by_name[rf["choices_for"]])
    if errors:
        return errors
    window = _request_window(domain, values)
    if window:
        earliest, latest = window
        if latest <= earliest:
            errors.append("latest: must be after earliest")
        elif latest - earliest > MAX_WINDOW:
            errors.append("latest: at most 14 days after earliest")
        elif latest <= datetime.now(earliest.tzinfo):
            errors.append("latest: must be in the future")
        duration = _duration(domain, values)
        if duration and not errors:
            unit, amount = duration
            zone = ZoneInfo(request["timezone"])
            if unit == "minutes" and timedelta(minutes=amount) > latest - earliest:
                errors.append("duration: longer than the window")
            if unit == "nights" and (latest.astimezone(zone).date() - earliest.astimezone(zone).date()).days < amount:
                errors.append("nights: more nights than the window holds")
    for rf in domain["request_fields"]:
        cap = rf.get("constrains")
        priced = next((p for p in domain["request_fields"] if cap and p.get("prices") == cap["field"]), None)
        if cap and priced and values.get(rf["name"]) is not None and values.get(priced["name"]):
            if not any(_compare(c["price"], cap["op"], values[rf["name"]]) for c in values[priced["name"]]):
                errors.append(f"{rf['name']}: no {priced['label'].lower()} choice fits")
    return errors


def bound_errors(domain: dict, request: dict, terms: dict) -> list[str]:
    """Checks terms against the request: inside the window with the requested length, fixed values unchanged,
    choices and their prices from the organizer's lists, and caps met."""
    errors = term_errors(domain["proposal_fields"], terms)
    if errors:
        return errors
    values = request["values"]
    roles = {f.get("role"): f["name"] for f in domain["proposal_fields"] if f.get("role")}
    window = _request_window(domain, values)
    if window and {"window_start", "window_end"} <= roles.keys():
        start, end = _aware(terms[roles["window_start"]]), _aware(terms[roles["window_end"]])
        if start < window[0] or end > window[1]:
            errors.append("start and end: must lie within the requested earliest and latest times")
        duration = _duration(domain, values)
        if duration:
            unit, amount = duration
            zone = ZoneInfo(request["timezone"])
            if unit == "minutes" and end - start != timedelta(minutes=amount):
                errors.append(f"end: must be exactly {amount} minutes after start")
            if unit == "nights" and (end.astimezone(zone).date() - start.astimezone(zone).date()).days != amount:
                errors.append(f"end: must be {amount} nights after start")
    for rf in domain["request_fields"]:
        value = values.get(rf["name"])
        if rf.get("sets") and value is not None and terms.get(rf["sets"]) != value:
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
        if cap and value is not None and not _compare(terms.get(cap["field"]), cap["op"], value):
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


def _list_errors(rf: dict, value, target: dict) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_CHOICES:
        return [f"{rf['name']}: must be a list of at most {MAX_CHOICES} choices"]
    if rf.get("prices"):
        ok = all(isinstance(c, dict) and set(c) == {"value", "price"} and isinstance(c["value"], str)
                 and 0 < len(c["value"].strip()) <= 80 and _is_number(c["price"], {"minimum": 0}) for c in value)
        names = [c["value"] for c in value] if ok else []
        if not ok:
            return [f"{rf['name']}: each choice needs a name and a price"]
    else:
        names = value
        if target["type"] == "enum" and any(v not in target["values"] for v in value):
            return [f"{rf['name']}: choices must be among {target['values']}"]
        if not all(isinstance(v, str) and 0 < len(v) <= 80 for v in value):
            return [f"{rf['name']}: choices must be text"]
    return [f"{rf['name']}: choices must be different"] if len(set(names)) != len(names) else []


def _request_window(domain: dict, values: dict) -> tuple[datetime, datetime] | None:
    roles = {f.get("role"): f["name"] for f in domain["request_fields"] if f.get("role")}
    earliest, latest = _aware(values.get(roles.get("window_earliest"))), _aware(values.get(roles.get("window_latest")))
    return (earliest, latest) if earliest and latest else None


def _duration(domain: dict, values: dict) -> tuple[str, float] | None:
    field = next((f for f in domain["request_fields"] if f.get("role") == "duration"), None)
    return (field["unit"], values[field["name"]]) if field and values.get(field["name"]) is not None else None


def _compare(value, op: str, bound) -> bool:
    return isinstance(value, (int, float)) and (value <= bound if op == "<=" else value >= bound)
