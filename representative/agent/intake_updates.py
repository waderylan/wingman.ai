"""Deterministic updates to the canonical private group-request draft."""

import copy
import re
from datetime import date, datetime, time as day_time, timedelta
from zoneinfo import ZoneInfo
from representative.agent.loop import ToolInputError
from schemas.requests import apply_context_edits, money_quote, request_errors, supplied_price_quote, supplied_total_quote
from schemas.timezones import explicit_zone

NO_PEOPLE_CHANGES = {"add": [], "remove": []}

CLOCK = re.compile(r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm)\b|\b\d{1,2}:\d{2}\b|\b(?:noon|midnight)\b|\b(?:at|between|from)\s+\d{1,2}(?::\d{2})?(?![\d/])\b", re.I)

DATE_RANGE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\s*(?:-|\u2013|\u2014|to)\s*(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b")

EXPLICIT_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}(?:/\d{4})?\b|\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2}\b", re.I)

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

WEEKDAY = re.compile(r"\b(" + "|".join(WEEKDAYS) + r")\b", re.I)

RELATIVE_DAY = re.compile(r"\b(day after tomorrow|tomorrow|today)\b", re.I)

CALENDAR_CHANGE = re.compile(
    r"\b(?:tonight|yesterday|weekends?)\b|"
    r"\b(?:this|next|last|coming|following)\s+(?:day|week|month|year|morning|evening|night)\b|"
    r"\b(?:in\s+)?(?:\d+|a|an|one|two|three|four|five|six|seven)\s+(?:days?|weeks?|months?|years?)\s+(?:later|earlier|from now)\b|"
    r"\bin\s+(?:\d+|a|an|one|two|three|four|five|six|seven)\s+(?:days?|weeks?|months?|years?)\b|"
    r"\b\d{1,2}(?:st|nd|rd|th)\b|"
    r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\b", re.I)


def _spending_cap(text: str) -> float | None:
    amount = r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*(k|thousand)?"
    patterns = [r"\b(?:budget|cap|limit|up to|no more than|maximum|max|under)\b[^0-9$.;\n]{0,24}\$?\s*" + amount]
    found = []
    for pattern in patterns:
        for match in re.finditer(pattern, text, re.I):
            if re.search(r"\b(?:no|without|not)\s+(?:(?:a|any|budget)\s+)?$", text[max(0, match.start() - 24):match.start()], re.I):
                continue
            value = float(match.group(1).replace(",", ""))
            value *= 1000 if match.group(2) else 1
            clause = re.split(r"[;\n]|,(?!\d{3}(?:\D|$))|(?<=[.!?])\s", text[match.start():], maxsplit=1)[0]
            if money_quote(clause, value):
                found.append((match.start(), value))
    return max(found, default=(0, None))[1]


def _date_bounds(text: str, now: datetime) -> tuple[date, date] | None:
    match = DATE_RANGE.search(text)
    if match:
        m0, d0, y0, m1, d1, y1 = match.groups()
        try:
            start = date(int(y0 or now.year), int(m0), int(d0))
            end = date(int(y1 or y0 or now.year), int(m1), int(d1))
            if end < start and not y1:
                end = end.replace(year=end.year + 1)
            return start, end
        except ValueError:
            raise ToolInputError("Those dates do not exist. Ask for the dates in ordinary language.")
    explicit = list(EXPLICIT_DATE.finditer(text))
    if explicit:
        if len(explicit) != 1:
            return None
        match = explicit[0]
        if re.search(r"\b(?:not|except|avoid|instead of|rather than)\s*$", text[:match.start()], re.I):
            return None
        # "till 12/8" or "after 12/8" names one end of the window, not a single day.
        if re.search(r"\b(?:till|til|until|through|thru|by|before|after|from|starting|since|to)\s*$", text[:match.start()], re.I):
            return None
        if re.match(r"\s*(?:-|to\b|through\b|until\b)", text[match.end():], re.I):
            return None
        literal = match.group()
        formats = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d", "%B %d", "%b %d")
        for pattern in formats:
            try:
                parsed = datetime.strptime(literal, pattern).date()
            except ValueError:
                continue
            day = parsed if "%Y" in pattern else parsed.replace(year=now.year)
            if "%Y" not in pattern and day < now.date():
                day = day.replace(year=day.year + 1)
            return day, day
        return None
    weekend = re.search(r"\b(?:(this|next)\s+weekend|(?:for|over|on)\s+(?:the\s+)?weekend)\b", text, re.I)
    if weekend:
        # A weekend is Saturday and Sunday. On either day, "this weekend" is the one already under way.
        saturday = now.date() + timedelta(days=5 - now.weekday())
        if weekend.group(1) and weekend.group(1).lower() == "next":
            saturday += timedelta(days=7)
        return max(saturday, now.date()), saturday + timedelta(days=1)
    return None


def relative_day(text: str, now: datetime) -> date | None:
    """One unambiguous relative date; explicit dates and multiple-day requests stay untouched."""
    if EXPLICIT_DATE.search(text):
        return None
    weekdays = list(WEEKDAY.finditer(text))
    days = list(RELATIVE_DAY.finditer(text))
    if len(weekdays) + len(days) != 1:
        return None
    match = (weekdays or days)[0]
    if re.search(r"\b(?:not|except|avoid|last|keep|retain|instead of|rather than)\s*(?:next\s*)?$", text[:match.start()], re.I):
        return None
    if weekdays:
        if len(re.findall(r"\b(?:" + "|".join(WEEKDAYS) + r")\b", text, re.I)) != 1:
            return None
        index = WEEKDAYS.index(weekdays[0].group(1).lower())
        return now.date() + timedelta(days=(index - now.weekday()) % 7 or 7)
    return now.date() + timedelta(days={"today": 0, "tomorrow": 1, "day after tomorrow": 2}[days[0].group(1).lower()])


def resolve_relative_window(request: dict, domain: dict, text: str, now: datetime):
    zone = ZoneInfo(request["timezone"])
    reference_zone = explicit_zone(text) or zone
    target = relative_day(text, now.astimezone(reference_zone))
    fields = {f.get("role"): f["name"] for f in domain["request_fields"] if f["type"] == "datetime"}
    start = request["values"].get(fields.get("window_earliest"))
    if target is None or start is None:
        return
    shift = target - datetime.fromisoformat(start).astimezone(reference_zone).date()
    for role in ("window_earliest", "window_latest"):
        name = fields.get(role)
        if name and request["values"].get(name):
            at = datetime.fromisoformat(request["values"][name]).astimezone(reference_zone) + shift
            request["values"][name] = at.astimezone(zone).isoformat()


def _time_value(value, zone: ZoneInfo, date_only: bool, latest: bool, source_zone: ZoneInfo | None = None) -> str:
    try:
        if date_only or re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value)):
            day = date.fromisoformat(str(value)[:10])
            if latest:
                day += timedelta(days=1)
            return datetime.combine(day, day_time.min, zone).isoformat()
        parsed = datetime.fromisoformat(value)
        if source_zone and source_zone.key != zone.key and parsed.tzinfo is not None:
            permitted = {parsed.replace(tzinfo=source_zone).utcoffset(), parsed.replace(tzinfo=zone).utcoffset()}
            if parsed.utcoffset() in permitted:
                return parsed.astimezone(zone).isoformat()
        return parsed.replace(tzinfo=source_zone or zone).astimezone(zone).isoformat()
    except (TypeError, ValueError):
        raise ToolInputError("The date could not be read. Resolve it internally or ask one natural question.")


def apply_draft_patch(domains, before: dict, dates: set[str], args: dict, text: str, owner_text: str,
           users: list[dict], now: datetime, clock_zone: ZoneInfo | None = None, *, expected_amount_fields=()) -> tuple[dict, set[str]]:
    """Apply sparse owner updates while preserving unrelated facts, clock times and price provenance."""
    request = copy.deepcopy(before)
    domain_id = next(iter(domains))
    if domain_id != before.get("domain"):
        request["values"], dates = {}, set()
    request["domain"] = domain_id
    domain = domains.get(domain_id)
    values = copy.deepcopy(args.get("values") or {})
    if not isinstance(values, dict):
        raise ToolInputError("values must be an object")
    request["values"].update(values)
    for name in args.get("clear_fields") or []:
        request["values"].pop(name, None)
        dates.discard(name)
    try:
        request["details"] = apply_context_edits(request["details"], args.get("context_edits", []), text)
    except ValueError as exc:
        raise ToolInputError(str(exc)) from exc
    people = args.get("people_changes") or NO_PEOPLE_CHANGES
    if set(people["add"]) & set(people["remove"]):
        raise ToolInputError("The same person cannot be both added and removed")
    known_users = {u["id"] for u in users}
    if any(i not in known_users for i in [*people["add"], *people["remove"]]):
        raise ToolInputError("Invitees must be people in the supplied directory.")
    request["invitees"] = [i for i in request["invitees"] if i not in people["remove"]]
    for person in people["add"]:
        if person not in request["invitees"]:
            request["invitees"].append(person)
    if not request["title"] and domain:
        request["title"] = domain["title"]
    if len(request["title"]) > 80 or len(request["details"]) > 1000:
        raise ToolInputError("Keep the title under 80 characters and details under 1000.")
    fields = {f["name"]: f for f in domain["request_fields"]}
    clock_only = bool(CLOCK.search(text)) and not any(pattern.search(text) for pattern in
        (EXPLICIT_DATE, WEEKDAY, RELATIVE_DAY, CALENDAR_CHANGE))
    saved_dates = set(dates)
    if any(k not in fields for k in values):
        raise ToolInputError("Use the plan's request fields: " + ", ".join(fields))
    cap = _spending_cap(text)
    caps = [f for f in fields.values() if f.get("constrains") and f.get("unit") == "usd"]
    if cap is not None and len(caps) == 1:
        values[caps[0]["name"]] = cap
        request["values"][caps[0]["name"]] = cap
    date_only = set(args.get("date_only") or [])
    if any(k not in fields or fields[k]["type"] != "datetime" for k in date_only):
        raise ToolInputError("date_only must name date fields of the selected type.")
    if any(not request["values"].get(k) for k in date_only):
        raise ToolInputError("Each date_only field needs its actual YYYY-MM-DD value. Interpret the supplied date into both window bounds; metadata alone does not supply a date.")
    for name, value in values.items():
        f = fields[name]
        if value is None or value == []:
            if name in before["values"]:
                request["values"][name] = before["values"][name]
            else:
                request["values"].pop(name, None)
            continue
        if f["type"] == "datetime" and value is not None:
            date_literal = bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value)))
            is_date = name in date_only or date_literal
            prior = before["values"].get(name)
            if CLOCK.search(text):
                if date_literal:
                    raise ToolInputError(f"{name}: the owner supplied a clock time; supply the full local date-time and omit this field from date_only")
                if name in date_only and datetime.fromisoformat(value).time() == day_time.min:
                    raise ToolInputError(f"{name}: date_only would discard the owner's explicit clock time; supply that clock time as a full date-time")
                is_date = False
            elif prior and name not in dates and is_date:
                # A date edit keeps a known clock; unrelated edits cannot widen a precise window.
                changed_day = date.fromisoformat(str(value)[:10])
                previous_time = datetime.fromisoformat(prior).time()
                value = datetime.combine(changed_day, previous_time).isoformat()
                is_date = False
            if name in dates and value == before["values"].get(name) and not CLOCK.search(text):
                is_date = True
            if is_date and name in dates and value == before["values"].get(name) and "T" in str(value):
                request["values"][name] = value
            else:
                if prior == value and not is_date:
                    request["values"][name] = prior
                else:
                    request["values"][name] = _time_value(value, ZoneInfo(request["timezone"]), is_date,
                        f.get("role") == "window_latest", clock_zone if CLOCK.search(text) else None)
            if clock_only and prior and f.get("role") in ("window_earliest", "window_latest"):
                # Clock changes cannot choose a different day. Date-only latest is exclusive midnight.
                zone = ZoneInfo(request["timezone"])
                saved_day = datetime.fromisoformat(prior).astimezone(zone).date()
                if name in saved_dates and f.get("role") == "window_latest":
                    saved_day -= timedelta(days=1)
                converted = datetime.fromisoformat(request["values"][name])
                # Keep the existing conversion of a clock in an explicitly named zone, including day rollover.
                saved_day += converted.date() - datetime.fromisoformat(str(value)).date()
                request["values"][name] = datetime.combine(saved_day, converted.timetz()).isoformat()
            if is_date:
                dates.add(name)
            else:
                dates.discard(name)
        if f["type"] == "number" and f.get("unit") == "usd" and value is not None:
            previous_value = before["values"].get(name)
            supported = ((supplied_total_quote(owner_text, value) or supplied_total_quote(
                text, value, amount_expected=name in expected_amount_fields))
                         if f.get("sets") else bool(money_quote(text, value)))
            if previous_value != value and not supported:
                if f.get("sets"):
                    request["values"][name] = None
                else:
                    if name in before["values"]:
                        request["values"][name] = before["values"][name]
                    else:
                        request["values"].pop(name, None)
        if f.get("prices") and isinstance(value, list):
            prior = {c["value"]: c.get("price") for c in before["values"].get(name, []) if isinstance(c, dict)}
            for choice in request["values"][name]:
                if not isinstance(choice, dict):
                    continue
                price = choice.get("price")
                alternatives = [c["value"] for c in request["values"][name] if isinstance(c, dict)]
                if price is None and prior.get(choice.get("value")) is not None and not supplied_price_quote(
                        text, str(choice.get("value", "")), None, alternatives):
                    choice["price"] = prior[choice["value"]]
                    price = choice["price"]
                direct = supplied_price_quote(owner_text, str(choice.get("value", "")), price,
                                              alternatives)
                if price is not None and prior.get(choice.get("value")) != price:
                    if not direct:
                        choice["price"] = None
                choice.setdefault("price", None)
    if clock_only:
        time_fields = {f.get("role"): f["name"] for f in fields.values() if f["type"] == "datetime"}
        start_name, end_name = time_fields.get("window_earliest"), time_fields.get("window_latest")
        start, end = (request["values"].get(name) for name in (start_name, end_name))
        if start and end and datetime.fromisoformat(end) <= datetime.fromisoformat(start):
            # A clock interval crossing midnight finishes on the following day.
            request["values"][end_name] = (datetime.fromisoformat(end) + timedelta(days=1)).isoformat()
    day = relative_day(text, now)
    bounds = _date_bounds(text, now) or ((day, day) if day else None)
    if bounds and not CLOCK.search(text):
        prior_fields = {f.get("role"): f["name"] for f in fields.values() if f["type"] == "datetime"}
        start_name = prior_fields.get("window_earliest")
        prior_start = before["values"].get(start_name)
        precise = prior_start and start_name not in dates
        for role, day in (("window_earliest", bounds[0]), ("window_latest", bounds[1])):
            f = next((f for f in fields.values() if f.get("role") == role), None)
            if f:
                previous_time = before["values"].get(f["name"])
                if precise and previous_time:
                    previous_at = datetime.fromisoformat(previous_time)
                    if bounds[0] == bounds[1]:
                        at = previous_at + (bounds[0] - datetime.fromisoformat(prior_start).date())
                    else:
                        at = datetime.combine(day, previous_at.timetz())
                    request["values"][f["name"]] = at.isoformat()
                    dates.discard(f["name"])
                else:
                    request["values"][f["name"]] = _time_value(day.isoformat(), ZoneInfo(request["timezone"]), True,
                                                               role == "window_latest")
                    dates.add(f["name"])
    resolve_relative_window(request, domain, text, now)
    for f in fields.values():
        if f.get("required") and f["type"] == "number" and f.get("unit") == "usd" and f.get("sets"):
            request["values"].setdefault(f["name"], None)
    problems = request_errors(domain, request, partial=True, now=now)
    if problems:
        raise ToolInputError("; ".join(problems[:6]))
    return request, dates
