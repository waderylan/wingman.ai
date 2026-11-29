"""Shared validation of organizer requests against declarative domain fields."""

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from schemas.proposals import aware_time as _aware, is_number as _is_number, same_value

MAX_WINDOW = timedelta(days=14)
MAX_CHOICES = 20


def choice_sets(domain: dict, request: dict) -> list[dict]:
    """Effective finite choices: supplied lists precede configured enum defaults."""
    result = []
    for field in domain["request_fields"]:
        supplied = request["values"].get(field["name"])
        if field.get("type") != "list" or not field.get("choices_for") or not isinstance(supplied, list) or not supplied:
            continue
        choices = [{"value": row["value"], "price": row.get("price")} if isinstance(row, dict)
                   else {"value": row, "price": None} for row in supplied]
        result.append({"field": field["choices_for"], "price_field": field.get("prices"), "choices": choices})
    supplied_fields = {item["field"] for item in result}
    for field in domain["proposal_fields"]:
        if field.get("values") and field["name"] not in supplied_fields:
            result.append({"field": field["name"], "price_field": None,
                           "choices": [{"value": value, "price": None} for value in field["values"]]})
    return result


def fixed_values(domain: dict, request: dict) -> dict:
    """Values fixed by present request fields or singleton effective choices."""
    result = {field["sets"]: request["values"][field["name"]] for field in domain["request_fields"]
              if field.get("sets") and field["name"] in request["values"]}
    for choices in choice_sets(domain, request):
        if len(choices["choices"]) == 1:
            only = choices["choices"][0]
            result.setdefault(choices["field"], only["value"])
            if choices["price_field"]:
                result.setdefault(choices["price_field"], only["price"])
    return result


def fixed_fields(domain: dict, request: dict, base: dict) -> set[str]:
    """Fixed current values that already match the cited base cannot be changed."""
    fixed = fixed_values(domain, request)
    return {field["name"] for field in domain["proposal_fields"]
            if field["name"] in fixed and field["name"] in base
            and same_value(field, base[field["name"]], fixed[field["name"]])}


def supplied_price_quote(text: str, name: str, price: float | None, alternatives=()) -> str | None:
    """A direct place-price statement in owner text; budgets and unpriced lists do not qualify."""
    names = [name]
    words = name.split()
    for size in range(1, len(words)):
        prefix = " ".join(words[:size])
        if prefix.casefold() not in ("the", "a", "an") and alternatives and sum(
                str(value).casefold().startswith(prefix.casefold()) for value in alternatives) == 1:
            names.append(prefix)
    prefix = r"\b(?:" + "|".join(re.escape(value) for value in names) + r")(?:['’]s)?\s+(?:for|at|is|costs?|priced(?: at)?|price(?: is)?)\s*"
    if price is None:
        match = re.search(prefix + r"(?:unknown|unsure|not known)\b", text, re.I)
        return match.group(0) if match else None
    pattern = prefix + r"\$?\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(k|thousand)?(?!\w|\.\d)"
    for match in re.finditer(pattern, text, re.I):
        amount = float(match.group(1).replace(",", "")) * (1000 if match.group(2) else 1)
        if amount == price:
            return match.group(0)
    return None


def request_values_schema(domain: dict) -> dict:
    """Partial request values for model tools, derived from the same declarative fields as validation."""
    targets = {f["name"]: f for f in domain["proposal_fields"]}
    properties = {}
    for field in domain["request_fields"]:
        kind = field["type"]
        spec = {"description": field["description"]}
        if kind == "list":
            target = targets[field["choices_for"]]
            if field.get("prices"):
                item = {"type": "object", "additionalProperties": False, "required": ["value", "price"],
                        "properties": {"value": {"type": "string", "description": "The place name; use the exact key value"},
                                       "price": {"type": ["number", "null"],
                                                 "description": "Owner-supplied price per person, or null when unknown"}}}
            else:
                item = {"type": "string", **({"enum": target["values"]} if target.get("values") else {})}
            spec.update(type="array", items=item, maxItems=MAX_CHOICES)
        elif kind == "number":
            spec.update(type=["number", "null"], **{k: field[k] for k in ("minimum", "maximum") if k in field})
        else:
            spec.update(type="string")
        properties[field["name"]] = spec
    return {"type": "object", "additionalProperties": False, "properties": properties}


def domain_errors(domain: dict) -> list[str]:
    """A domain is usable only if every text and number term comes from the request, so the planner chooses
    only times and enum values."""
    covered = set()
    for rf in domain["request_fields"]:
        covered |= {rf.get("sets"), rf.get("choices_for"), rf.get("prices")}
    return [f"{f['name']}: not set by any request field" for f in domain["proposal_fields"]
            if f["type"] in ("string", "number") and f["name"] not in covered]


def request_errors(domain: dict, request: dict, *, partial: bool = False, now: datetime | None = None) -> list[str]:
    """Checks request values against the domain's request fields; the JSON Schema is checked first by the caller."""
    errors = []
    values = request["values"]
    by_name = {f["name"]: f for f in domain["proposal_fields"]}
    known = {f["name"] for f in domain["request_fields"]}
    errors += [f"{key}: not a request field of {domain['id']}" for key in values if key not in known]
    try:
        ZoneInfo(request["timezone"])
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        errors.append("timezone: not an IANA timezone")
    for rf in domain["request_fields"]:
        value = values.get(rf["name"])
        if value is None or value == []:
            unknown_money = rf["type"] == "number" and rf.get("unit") == "usd" and rf.get("sets")
            if rf.get("required") and not partial and not (unknown_money and rf["name"] in values):
                errors.append(f"{rf['name']}: required")
            continue
        if rf["type"] == "number" and not _is_number(value, rf):
            errors.append(f"{rf['name']}: must be a number from {rf.get('minimum', 0)} to {rf.get('maximum', 'any')}")
        elif rf["type"] == "string" and not (isinstance(value, str) and 0 < len(value.strip()) <= 200):
            errors.append(f"{rf['name']}: must be text of 1-200 characters")
        elif rf["type"] == "datetime" and _aware(value) is None:
            errors.append(f"{rf['name']}: must be an ISO 8601 date-time with an offset")
        elif rf["type"] == "list":
            errors += _list_errors(rf, value, by_name[rf["choices_for"]])
    if errors:
        return errors
    window = request_window(domain, values)
    if window:
        earliest, latest = window
        if latest <= earliest:
            errors.append("latest: must be after earliest")
        elif latest - earliest > MAX_WINDOW:
            errors.append("latest: at most 14 days after earliest")
        elif latest <= (now or datetime.now(earliest.tzinfo)):
            errors.append("latest: must be in the future")
        duration = request_duration(domain, values)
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
            if not any(c["price"] is None or compare_bound(c["price"], cap["op"], values[rf["name"]])
                       for c in values[priced["name"]]):
                errors.append(f"{rf['name']}: no {priced['label'].lower()} choice fits")
    return errors


def _list_errors(rf: dict, value, target: dict) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_CHOICES:
        return [f"{rf['name']}: must be a list of at most {MAX_CHOICES} choices"]
    if rf.get("prices"):
        ok = all(isinstance(c, dict) and set(c) == {"value", "price"} and isinstance(c["value"], str)
                 and 0 < len(c["value"].strip()) <= 80
                 and (c["price"] is None or _is_number(c["price"], {"minimum": 0})) for c in value)
        names = [c["value"] for c in value] if ok else []
        if not ok:
            return [f"{rf['name']}: each choice must use exactly the keys value (place name) and price (null when unknown)"]
    else:
        names = value
        if target["type"] == "enum" and any(v not in target["values"] for v in value):
            return [f"{rf['name']}: choices must be among {target['values']}"]
        if not all(isinstance(v, str) and 0 < len(v) <= 80 for v in value):
            return [f"{rf['name']}: choices must be text"]
    return [f"{rf['name']}: choices must be different"] if len(set(names)) != len(names) else []


def request_window(domain: dict, values: dict) -> tuple[datetime, datetime] | None:
    roles = {f.get("role"): f["name"] for f in domain["request_fields"] if f.get("role")}
    earliest, latest = _aware(values.get(roles.get("window_earliest"))), _aware(values.get(roles.get("window_latest")))
    return (earliest, latest) if earliest and latest else None


def request_duration(domain: dict, values: dict) -> tuple[str, float] | None:
    field = next((f for f in domain["request_fields"] if f.get("role") == "duration"), None)
    return (field["unit"], values[field["name"]]) if field and values.get(field["name"]) is not None else None


def compare_bound(value, op: str, bound) -> bool:
    return isinstance(value, (int, float)) and (value <= bound if op == "<=" else value >= bound)
