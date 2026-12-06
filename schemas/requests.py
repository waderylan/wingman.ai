"""Shared validation of organizer requests against declarative domain fields."""

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from schemas.proposals import aware_time as _aware, is_number as _is_number, same_value, field_applies

MAX_WINDOW = timedelta(days=14)
MAX_CHOICES = 20


def resolved_title(before: dict, candidate: dict, title: str | None, rename_title: bool, default_title: str) -> str:
    if rename_title:
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 80:
            raise ValueError("Supply a name between 1 and 80 characters for the rename")
        return title.strip()
    previous = before.get("title") or ""
    old_activity = before.get("values", {}).get("activity") or ""
    if previous not in ("", default_title, old_activity[:80]):
        return previous
    activity = candidate.get("values", {}).get("activity") or ""
    if previous and activity == old_activity:
        return previous
    return activity[:80] or default_title


CONTEXT_EDITS_SCHEMA = {"type": "array", "maxItems": 20,
    "description": "Only current owner changes to untyped arrangements. [] preserves all saved context exactly, including on questions and confirmations. Do not rewrite context merely because a typed value changes.",
    "items": {"type": "object", "additionalProperties": False, "required": ["before", "after"], "properties": {
        "before": {"type": "string", "maxLength": 1000, "description": "The smallest exact saved substring being replaced or removed; empty when adding a new arrangement."},
        "after": {"type": "string", "maxLength": 1000, "description": "The new arrangement, or empty to remove the selected obsolete text. Preserve unrelated text; keep typed facts in values."}}}}


def apply_context_edits(details: str, edits: list[dict], source: str) -> str:
    for edit in edits:
        before, after = edit["before"], edit["after"]
        if edit.get("source_quote") and edit["source_quote"] not in source:
            raise ValueError("A supplied context source quote must occur in the current owner message")
        if before == after:
            continue
        if before:
            if details.count(before) != 1:
                raise ValueError("Select one exact saved context substring; leave unrelated arrangements unchanged")
            details = details.replace(before, after, 1)
        elif after and after not in details.splitlines():
            details = details + ("\n" if details else "") + after
    if len(details) > 1000:
        raise ValueError("Keep public arrangements under 1000 characters")
    return details


NUMBER_WORDS = dict(zip("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(), range(20)))
NUMBER_WORDS.update(dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10))))
_NUMBER_TEXT = "|".join([*NUMBER_WORDS, "hundred", "thousand", "and", "an", "a", "half", "halves", "quarter", "quarters", "of"])
_DURATION = re.compile(r"\b(?P<amount>\d+/\d+|\d+(?:\.\d+)?|(?:" + _NUMBER_TEXT + r")(?:[ -]+(?:" + _NUMBER_TEXT + r"))*)[ -]*(?P<unit>minutes?|mins?|hours?|hrs?|days?|nights?)\b"
                       r"(?:[ ]+and[ ]+(?P<fraction>(?:a|an|one|three)[ -]+(?:half|quarters?))\b)?", re.I)


def _quantity(text: str) -> float:
    try:
        return float(text)
    except ValueError:
        pass
    if re.fullmatch(r"\d+/\d+", text):
        numerator, denominator = map(int, text.split("/"))
        if not denominator:
            raise ValueError("The stated duration fraction has no valid denominator")
        return numerator / denominator
    words = text.lower().replace("-", " ").split()
    fractions = {"half": 0.5, "halves": 0.5, "quarter": 0.25, "quarters": 0.25}
    if "and" in words and any(word in fractions for word in words):
        index = words.index("and")
        return _quantity(" ".join(words[:index])) + _quantity(" ".join(words[index + 1:]))
    for index, word in enumerate(words):
        if word in fractions and all(part in ("of", "an", "a") for part in words[index + 1:]):
            return (_quantity(" ".join(words[:index])) if index else 1) * fractions[word]
    if words in (["a"], ["an"]):
        return 1
    total, value = 0, 0
    for word in words:
        if word in NUMBER_WORDS:
            value += NUMBER_WORDS[word]
        elif word == "hundred":
            value *= 100
        elif word == "thousand":
            total, value = total + value * 1000, 0
        elif word != "and":
            raise ValueError("Quote the activity length with its number and time unit")
    return total + value


def quoted_duration(quote: str | None, text: str, unit: str, *, changed: bool) -> float | None:
    """The activity length the message states, or None when the message and the patch change no length."""
    if isinstance(quote, str) and quote in text and _DURATION.search(quote):
        return duration_from_quote(quote, unit)
    if changed or (quote and _DURATION.search(text)):
        raise ValueError("A changed activity length needs duration_quote copied from this message with its number "
                         "and unit. Availability bounds are not duration; omit duration when no length is stated.")
    return None


def duration_from_quote(quote: str, unit: str) -> float:
    factors = {"minute": 1, "min": 1, "hour": 60, "hr": 60, "day": 1440, "night": 1440}
    matches = list(_DURATION.finditer(quote))
    remaining = _DURATION.sub("", quote)
    remaining = re.sub(r"\band\b", "", remaining, flags=re.I)
    stated_clause = len(matches) == 1 and re.search(
        r"\b(?:lasts?|takes?|duration(?:\s+(?:is|of))?|length(?:\s+(?:is|of))?)\s*$",
        quote[:matches[0].start()], re.I) and not re.search(
        r"\b(?:window|availability|available|time slot)\b", quote[:matches[0].start()], re.I)
    if not matches or (remaining.strip(" ,+\t\r\n") and not stated_clause) or unit.rstrip("s") not in factors:
        raise ValueError("Quote the stated activity length with its number and time unit, not the availability window")
    minutes = sum((_quantity(match["amount"]) + (_quantity(match["fraction"]) if match["fraction"] else 0))
                  * factors[match["unit"].lower().rstrip("s")] for match in matches)
    value = minutes / factors[unit.rstrip("s")]
    return int(value) if value.is_integer() else value


def choice_price(domain: dict, values: dict, field: dict, choice: dict):
    total = next((values[f["name"]] for f in domain["request_fields"]
                  if f.get("sets") == field.get("prices") and values.get(f["name"]) is not None), None)
    return total if total is not None else choice.get("price")


def choice_sets(domain: dict, request: dict) -> list[dict]:
    """Effective finite choices: supplied lists precede configured enum defaults."""
    result = []
    for field in domain["request_fields"]:
        supplied = request["values"].get(field["name"])
        if field.get("type") != "list" or not field.get("choices_for") or not isinstance(supplied, list) or not supplied:
            continue
        choices = [{"value": row["value"], "price": choice_price(domain, request["values"], field, row)} if isinstance(row, dict)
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
              if field.get("sets") and field["name"] in request["values"]
              and not (field.get("unit") == "usd" and request["values"][field["name"]] is None)}
    for choices in choice_sets(domain, request):
        if len(choices["choices"]) == 1:
            only = choices["choices"][0]
            result.setdefault(choices["field"], only["value"])
            if choices["price_field"] and only["price"] is not None:
                result.setdefault(choices["price_field"], only["price"])
    return result


def fixed_fields(domain: dict, request: dict, base: dict) -> set[str]:
    """Fixed current values that already match the cited base cannot be changed."""
    fixed = fixed_values(domain, request)
    return {field["name"] for field in domain["proposal_fields"]
            if field["name"] in fixed and field["name"] in base
            and same_value(field, base[field["name"]], fixed[field["name"]])}


def money_quote(text: str, amount: float, *, complete=False) -> str | None:
    """Find affirmative USD evidence, retaining qualifiers on the owner's whole statement.

    This checks stated evidence rather than proving arbitrary prose or market prices.
    A cap need not describe a complete purchase; a supplied price or total must.
    """
    literal = re.escape(f"{amount:g}") + (r"0*" if "." in f"{amount:g}" else r"(?:\.0+)?")
    scaled = rf"|{re.escape(f'{amount / 1000:g}')}\s*(?:k|thousand)" if amount else ""
    numeric = rf"(?<![\w.])(?:{literal}{scaled})(?!\w|\.\d)"
    foreign = r"[€£¥₹₩₽]|\b(?:EUR|GBP|CAD|AUD|NZD|JPY|CNY|INR|MXN|CHF|SEK|NOK|DKK|BRL|Canadian|Australian|euros?|pounds?|yen)\b"
    usd = rf"(?:\bUSD\s*|\bUS\$\s*){numeric}|{numeric}\s*(?:USD\b|U\.?S\.? dollars?\b)"
    units = r"\s*(?:minutes?|mins?|hours?|hrs?|days?|nights?|weeks?|months?|people|participants?|miles?|kilomet(?:er|re)s?)\b"
    statements = text.splitlines()
    for index, statement in enumerate(statements):
        normalized = statement.replace(",", "")
        if not re.search(numeric, normalized):
            if amount == 0 and re.search(r"\b(?:free|no (?:fee|cost|charge)|zero (?:fee|cost))\b", statement, re.I):
                normalized += " 0"
            else:
                continue
        if re.search(foreign, statement, re.I) and not re.search(usd, normalized, re.I):
            continue
        if re.search(numeric + units, normalized, re.I):
            continue
        if re.search(r"\b(?:not|isn't|isn’t|wasn't|wasn’t|was|were|never|no longer|nobody|no one|none|anything but|other than|used to|previously|formerly|paid)\b[^.;\n]{0,60}" + numeric, normalized, re.I):
            continue
        if re.search(r"\bno (?:person|participant|member|owner)\b[^.;\n]{0,60}" + numeric, normalized, re.I):
            continue
        if amount == 0 and re.search(r"\bnot\s+(?:free|zero)\b", normalized, re.I):
            continue
        if complete:
            # Commas and semicolons cannot detach mandatory extras from a quoted amount.
            qualifiers = "\n".join([normalized, *statements[index + 1:]])
            qualifiers = re.sub(
                r"\bno\b(?:(?!\b(?:but|however|except|although|yet)\b)[^.;\n]){0,120}?\b(?:extra|additional)\s+"
                r"(?:purchases?|payments?|spending|costs?|fees?|charges?)\s+"
                r"(?:(?:is|are)\s+)?(?:required|needed|necessary)\b", "", qualifiers, flags=re.I)
            qualifiers = re.sub(
                r"\bno\s+(?:extra|additional)\s+(?:costs?|fees?|charges?)\b"
                r"(?!\s+(?:(?:is|are)\s+)?(?:included|covered|known|confirmed|listed|quoted)\b)",
                "", qualifiers, flags=re.I)
            incomplete = (r"\b(?:before|excluding|excludes?|without|plus)\s+(?:(?:all|the|mandatory)\s+)?(?:tax|tip|fees?|charges?|rentals?|equipment)\b"
                          r"|\b(?:not including|exclusive of|does not include|doesn't include|isn't included|aren't included)\b"
                          r"|(?:\bplus\b|\+)\s*(?:[$€£¥]|(?:USD|EUR|GBP|CAD|AUD|JPY)\b|\d)"
                          r"|\b(?:tax(?:es)?|tips?|fees?|mandatory\s+\w+)\b[^.;\n]{0,40}\b(?:excluded|extra|separate|unknown|not included)\b"
                          r"|\b(?:extra|additional|unknown|unconfirmed|not included|not (?:the |a )?(?:full |complete )?total)\b"
                          r"|\bper (?:night|room|item)|/night|\bnightly\b")
            if re.search(incomplete, qualifiers, re.I):
                continue
            later = "\n".join(statements[index + 1:])
            if re.search(r"\b(?:price|cost|total|fee|amount)\b[^.;\n]{0,50}\b(?:unknown|unconfirmed|not known)\b", later, re.I):
                continue
        return statement.strip()
    return None


def supplied_price_quote(text: str, name: str, price: float | None, alternatives=()) -> str | None:
    """A direct place-price statement in owner text; budgets and unpriced lists do not qualify."""
    names = [name]
    words = name.split()
    for size in range(1, len(words)):
        prefix = " ".join(words[:size])
        if prefix.casefold() not in ("the", "a", "an") and alternatives and sum(
                str(value).casefold().startswith(prefix.casefold()) for value in alternatives) == 1:
            names.append(prefix)
    named = r"\b(?:" + "|".join(re.escape(value) for value in names) + r")(?!\w)"
    statements = text.splitlines()
    relevant = [(index, statement) for index, statement in enumerate(statements)
                if re.search(named, statement, re.I) and re.search(
                    r"[$€£¥]|\b(?:USD|costs?|price|priced|total|fees?|charges?|unknown|unsure|tax(?:es)?)\b", statement, re.I)]
    if not relevant:
        return None
    index, statement = relevant[-1]
    prefix = named + r"(?:['’]s)?\s+(?:(?:for|at|is|costs?|priced(?: at)?|price(?: is)?)\s*|(?=\$|USD\b))"
    if price is None:
        match = re.search(prefix + r"(?:unknown|unsure|not known)\b", statement, re.I)
        return match.group(0) if match else None
    pattern = prefix + r"\$?\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(k|thousand)?(?!\w|\.\d)"
    for match in re.finditer(pattern, statement, re.I):
        amount = float(match.group(1).replace(",", "")) * (1000 if match.group(2) else 1)
        if (amount == price and money_quote(statement, price, complete=True)
                and money_quote("\n".join(statements[index:]), price, complete=True)):
            return statement.strip()
    return None


def supplied_total_quote(text: str, amount: float, *, amount_expected=False) -> str | None:
    """Locate an owner price assertion; a ceiling or an unrelated number supplies no total."""
    if not money_quote(text, amount, complete=True):
        return None
    evidence = "\n".join(statement for statement in text.splitlines()
                         if money_quote(statement, amount, complete=True))
    literal = f"{amount:g}"
    number = re.escape(literal) + (r"0*" if "." in literal else r"(?:\.0+)?")
    numeric = rf"(?<![\d.]){number}(?!\d|\.\d)"
    ceiling = r"\b(?:budget|cap|ceiling|limit|max(?:imum)?|under|below|up to|at most|less than|more than|not exceed)\b"
    for passage in re.split(r"[;\n]|,(?!\d{3}(?:\D|$))|(?<=[.!?])\s+(?=[A-Za-z])", evidence):
        normalized = passage.replace(",", "")
        foreign = r"[€£¥₹₩₽]|\b(?:EUR|GBP|CAD|AUD|NZD|JPY|CNY|INR|MXN|CHF|SEK|NOK|DKK|BRL)\b"
        usd_amount = r"(?:\bUSD\s*|\bUS\$\s*)" + numeric + "|" + numeric + r"\s*(?:USD\b|U\.?S\.? dollars?\b)"
        if re.search(foreign, normalized, re.I) and not re.search(usd_amount, normalized, re.I):
            continue
        if re.search(numeric + r"\s*(?:minutes?|hours?|days?|people|participants?)\b", normalized, re.I):
            continue
        if amount == 0 and re.search(r"\b(?:free|no (?:fee|cost|charge)|zero (?:fee|cost))\b", normalized, re.I) and not re.search(ceiling, normalized, re.I):
            return passage.strip()
        if not re.search(numeric, normalized):
            continue
        if re.search(r"\bper (?:night|room|item)|/night|\bnightly\b", normalized, re.I):
            continue
        person = r"\b(?:each|per person|per participant|a head)\b"
        currency_amount = r"(?:\$\s*|\bUSD\s*)" + numeric + "|" + numeric + r"\s*(?:USD\b|dollars?\b)"
        if not re.search(ceiling, normalized, re.I) and re.search(person, normalized, re.I) and re.search(currency_amount, normalized, re.I):
            return passage.strip()
        # An explicit price statement can coexist with a separate ceiling in the same sentence.
        price = re.search(r"\b(?:costs?|price|fee|total|charge)\b(?:(?!" + ceiling + r")[^;\n,]){0,60}?" + numeric, normalized, re.I)
        if price:
            before = normalized[:price.start()]
            if not re.search(ceiling, before, re.I):
                return passage.strip()
        if amount_expected and not re.search(ceiling, normalized, re.I):
            return passage.strip()
    return None


def request_values_schema(domain: dict) -> dict:
    """Partial request values for model tools, derived from the same declarative fields as validation."""
    targets = {f["name"]: f for f in domain["proposal_fields"]}
    properties = {}
    for field in domain["request_fields"]:
        kind = field["type"]
        spec = {"description": field["description"]}
        if field.get("role") == "duration":
            spec["description"] += " This is the stated activity length, not the size of the availability window. Omit when unspecified; never calculate it from earliest/latest bounds."
        if kind == "list":
            target = targets[field["choices_for"]]
            if field.get("prices"):
                item = {"type": "object", "additionalProperties": False, "required": ["value", "price"],
                        "properties": {"value": {"type": "string", "minLength": 1, "maxLength": 80, "description": "The short name of a real named alternative; never copy the whole activity description"},
                                       "price": {"type": ["number", "null"], "minimum": 0,
                                                 "description": "Owner-supplied price per person, or null when unknown"}}}
            else:
                item = {"type": "string", **({"enum": target["values"]} if target.get("values") else {})}
            spec.update(type="array", items=item, maxItems=MAX_CHOICES)
        elif kind == "number":
            spec.update(type=["number", "null"], **{k: field[k] for k in ("minimum", "maximum") if k in field})
        elif kind == "enum":
            spec.update(type="string", enum=field["values"])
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
            if f["type"] in ("string", "number") and not (f["type"] == "string" and f.get("generated")) and f["name"] not in covered]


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
    research = domain.get("research")
    needs_discovery = research and (not research["choices_field"] or not values.get(research["choices_field"]))
    if needs_discovery and request.get("web_search") and not partial and not values.get(research["context_field"]):
        errors.append(f"{research['context_field']}: required for search")
    for rf in domain["request_fields"]:
        value = values.get(rf["name"])
        if value is None or value == []:
            unknown_money = rf["type"] == "number" and rf.get("unit") == "usd" and rf.get("sets")
            discovery = (domain.get("research") or {}).get("choices_field") == rf["name"] and request.get("web_search")
            if rf.get("required") and not partial and not discovery and not (unknown_money and rf["name"] in values):
                errors.append(f"{rf['name']}: required")
            continue
        if rf["type"] == "number" and not _is_number(value, rf):
            errors.append(f"{rf['name']}: must be a number from {rf.get('minimum', 0)} to {rf.get('maximum', 'any')}")
        elif rf["type"] == "string" and not (isinstance(value, str) and 0 < len(value.strip()) <= 200):
            errors.append(f"{rf['name']}: must be text of 1-200 characters")
        elif rf["type"] == "enum" and value not in rf["values"]:
            errors.append(f"{rf['name']}: must be one of {rf['values']}")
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
        if not partial and cap and priced and values.get(rf["name"]) is not None and values.get(priced["name"]):
            if not any(choice_price(domain, values, priced, c) is None or compare_bound(choice_price(domain, values, priced, c), cap["op"], values[rf["name"]])
                       for c in values[priced["name"]]):
                errors.append(f"{rf['name']}: no {priced['label'].lower()} choice fits")
        if not partial and cap and values.get(rf["name"]) is not None:
            amount = fixed_values(domain, request).get(cap["field"])
            if amount is not None and not compare_bound(amount, cap["op"], values[rf["name"]]):
                errors.append(f"{rf['name']}: the supplied total exceeds this limit")
    if not partial:
        fixed = fixed_values(domain, request)
        for field in domain["proposal_fields"]:
            condition = field.get("applicable_when")
            if (field.get("unit") == "usd" and condition and condition["field"] in fixed
                    and not field_applies(field, fixed) and fixed.get(field["name"], 0) not in (None, 0)):
                errors.append(f"{field['name']}: conflicts with the stated spending scope")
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
