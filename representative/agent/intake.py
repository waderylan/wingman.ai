"""Private group setup: maintain a validated draft without creating a group or changing owner records."""

import asyncio
import copy
import json
import re
import time
import uuid
from datetime import date, datetime, time as day_time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from representative.agent.loop import Tool, ToolInputError, build_tool_loop
from representative.agent.owner_chat import names_type, next_days
from representative.schemas import validation_errors
from schemas.requests import request_errors

MAX_MESSAGE_CHARS = 2000
ALL_PEOPLE = re.compile(r"\b(everyone|everybody|all (?:the )?(?:people|participants|users))\b", re.I)
CLOCK = re.compile(r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm)\b|\b\d{1,2}:\d{2}\b", re.I)
DATE_RANGE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\s*(?:-|\u2013|\u2014|to)\s*(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b")

SYSTEM_PROMPT = """You help {name}, a simulated user, describe a group plan in ordinary language.
Now: {now:%A %Y-%m-%d %H:%M} in {zone}. Upcoming dates: {days}.
The complete supported group configurations follow. Use only the selected type's request_fields; read their descriptions, roles, units, sets, choices_for, prices and constrains together.
{types}
People (the owner is already organizer and never an invitee): {users}
Current private setup draft:
{draft}
Rules:
- Infer a clear type from the owner's intent. A named activity within a trip is a trip, not a reason to ask which menu item it is. Ask only if genuinely ambiguous.
- Call update_draft once every turn, including when information is incomplete. Patch only facts the owner supplied or clear interpretations of their words. Omitted fields retain their prior values; use clear_fields only when the owner removes a fact. Include prior facts when changing type only if they still apply. Never select people merely because they appear in the directory.
- Keep money per person when its field says per person. A budget is a ceiling, never a destination's cost. Priced choices are {{"value": name, "price": null}} unless the owner actually supplies an estimated price for that choice. Never invent a zero, optional cap, fee, price, duration or time.
- When supplying a known choice price, put an exact owner quote mentioning that choice and amount in price_quotes, keyed by the choice name. Leave unknown prices null. Required fixed fees not stated by the owner are null too; they do not need another setup question.
- Duration follows the selected field's unit: nights for an overnight trip, minutes only for fields whose unit is minutes. Do not ask for a second duration.
- Resolve relative days from the calendar above. For dates without a chosen time, write YYYY-MM-DD and list that field in date_only. The latest date is inclusive. Internal exact times are wall-clock values in {zone}; the application supplies the offset. Never ask the owner for ISO timestamps or timezone syntax.
- "Everyone" means every other listed person. Keep the owner's named subset when they specify one.
- title is a short name for the requested plan. details is the owner's purpose or activity in their words, not the private setup transcript.
- The application generates its short question or summary from the validated draft. Do not generate prose; call update_draft with the owner's facts.
- Setup has no owner-write tools and creates no group. The owner reviews before Create.
"""


def current_time(zone: ZoneInfo) -> datetime:
    return datetime.now(zone)


def describe_types(domains: dict[str, dict]) -> str:
    return json.dumps(list(domains.values()), ensure_ascii=False)


def request_problems(request: dict, domains: dict[str, dict], user_ids: set[str], now=None) -> list[str]:
    domain = domains.get(request.get("domain"))
    if domain is None:
        return ["domain: required"]
    errors = validation_errors("group-request.schema.json", request)
    errors += request_errors(domain, request, now=now)
    errors += [f"invitees: no user {i!r}" for i in request["invitees"] if i not in user_ids]
    return errors


def _number_mentioned(value, texts: str) -> bool:
    if value == 0 and re.search(r"\b(free|no (?:fee|cost)|zero)\b", texts, re.I):
        return True
    numbers = [float(n.replace(",", "")) * (1000 if scale else 1)
               for n, scale in re.findall(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(?:\s*(k|thousand))?(?![\w.])", texts, re.I)]
    return value in numbers


def _spending_cap(text: str) -> float | None:
    amount = r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*(k|thousand)?"
    patterns = [r"\b(?:budget|cap|limit|up to|no more than|maximum|max)\b[^0-9$]{0,24}\$?\s*" + amount,
                r"\$?\s*" + amount + r"\s*(?:(?:a|per)\s+person|each)\b"]
    found = []
    for pattern in patterns:
        for match in re.finditer(pattern, text, re.I):
            value = float(match.group(1).replace(",", ""))
            found.append((match.start(), value * (1000 if match.group(2) else 1)))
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
    weekend = re.search(r"\b(this|next)?\s*weekend\b", text, re.I)
    if weekend:
        friday = now.date() + timedelta(days=(4 - now.weekday()) % 7)
        if weekend.group(1) and weekend.group(1).lower() == "next":
            friday += timedelta(days=7)
        return friday, friday + timedelta(days=2)
    return None


def _time_value(value, zone: ZoneInfo, date_only: bool, latest: bool) -> str:
    try:
        if date_only or re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value)):
            day = date.fromisoformat(str(value)[:10])
            if latest:
                day += timedelta(days=1)
            return datetime.combine(day, day_time.min, zone).isoformat()
        return datetime.fromisoformat(value).replace(tzinfo=zone).isoformat()
    except (TypeError, ValueError):
        raise ToolInputError("The date could not be read. Resolve it internally or ask one natural question.")


def _missing(request: dict, domain: dict | None, errors: list[str]) -> list[str]:
    if domain is None:
        return ["Group type"]
    labels = []
    if not request["invitees"]:
        labels.append("People")
    invalid = {e.split(":", 1)[0] for e in errors}
    for f in domain["request_fields"]:
        absent = f.get("required") and (f["name"] not in request["values"] or request["values"][f["name"]] in ("", []))
        if absent or f["name"] in invalid or (f.get("role") == "duration" and "duration" in invalid):
            label = "Dates" if f["type"] == "datetime" else f.get("label", f["description"])
            if label not in labels:
                labels.append(label)
    if errors and not labels:
        labels.append("Request details")
    return labels


def _question(missing: list[str], domain: dict | None) -> str:
    questions = []
    for label in missing[:2]:
        if label == "People":
            questions.append("Who's coming?")
        elif label == "Group type":
            questions.append("What would you like the group to plan?")
        elif label == "Dates":
            questions.append("What dates should I work within?")
        else:
            field = next((f for f in domain["request_fields"] if f.get("label") == label), None) if domain else None
            if field and field.get("role") == "duration":
                questions.append("How many nights away?" if field.get("unit") == "nights" else "How long should it last?")
            elif field and field["type"] == "list":
                questions.append(f"Which {label.lower()} are you considering?")
            else:
                questions.append(f"What {label.lower()} should I use?")
    return " ".join(questions)


def _join(items: list[str], conjunction: str = "and") -> str:
    return f" {conjunction} ".join(items) if len(items) < 3 else ", ".join(items[:-1]) + f" {conjunction} " + items[-1]


def _summary(request: dict, domain: dict, date_only: set[str], users: list[dict]) -> str:
    values = request["values"]
    names = [u["name"] for u in users if u["id"] in request["invitees"]]
    facts, unknown = [], False
    roles = {f.get("role"): f for f in domain["request_fields"] if f.get("role")}
    duration = roles.get("duration")
    if duration and values.get(duration["name"]) is not None:
        amount = values[duration["name"]]
        unit = "night" if duration.get("unit") == "nights" else "minute"
        facts.append(f"{amount:g} {unit}{'' if amount == 1 else 's'}")
    if "window_earliest" in roles and "window_latest" in roles:
        first, last = roles["window_earliest"], roles["window_latest"]
        start, end = datetime.fromisoformat(values[first["name"]]), datetime.fromisoformat(values[last["name"]])
        if last["name"] in date_only:
            end -= timedelta(days=1)
        dates = f"{start:%b} {start.day}"
        if start.date() != end.date():
            dates += f" to {end:%b} {end.day}"
        facts.append(dates)
    for f in domain["request_fields"]:
        value = values.get(f["name"])
        if f.get("prices") and value:
            facts.append(_join([c["value"] for c in value[:3]], "or") + (f" and {len(value) - 3} more" if len(value) > 3 else ""))
            unknown |= any(c["price"] is None for c in value)
        elif f.get("constrains") and value is not None:
            suffix = " per person" if "per person" in (f.get("label", "") + f["description"]).lower() else ""
            facts.append(f"up to ${value:,.0f}{suffix}")
        elif f["type"] == "list" and value:
            facts.append(_join([v.replace("_", " ") for v in value]))
        elif f.get("sets") and f.get("unit") == "usd":
            unknown |= value is None
    answer = f"{request['title']} with {_join(names)}: {'; '.join(facts)}."
    if unknown:
        answer += " Costs remain unknown."
    return answer if len(answer) <= 500 else f"{request['title']} with {_join(names)} is ready to review." + (" Costs remain unknown." if unknown else "")


class Intake:
    def __init__(self, profile: dict, domains: dict[str, dict], model, transcripts_dir: Path):
        self.profile = profile
        self.domains = domains
        self.model = model
        self.dir = transcripts_dir
        self.dir.mkdir(exist_ok=True)
        self._lock = asyncio.Lock()

    def transcript(self, draft_id: str) -> list[dict]:
        path = self.dir / f"{draft_id}.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def _append(self, draft_id: str, entry: dict):
        with (self.dir / f"{draft_id}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    def _patch(self, before: dict, dates: set[str], args: dict, text: str, owner_text: str,
               users: list[dict], now: datetime) -> tuple[dict, set[str]]:
        request = copy.deepcopy(before)
        domain_id = args.get("domain") or before.get("domain")
        named = [d["id"] for d in self.domains.values() if names_type(text, d)]
        if len(named) == 1:
            domain_id = named[0]
        if domain_id is not None and domain_id not in self.domains:
            raise ToolInputError("Choose a supported group type from the configuration.")
        if domain_id != before.get("domain"):
            request["values"], dates = {}, set()
        request["domain"] = domain_id
        domain = self.domains.get(domain_id)
        values = copy.deepcopy(args.get("values") or {})
        if not isinstance(values, dict):
            raise ToolInputError("values must be an object")
        request["values"].update(values)
        for name in args.get("clear_fields") or []:
            request["values"].pop(name, None)
            dates.discard(name)
        if args.get("title") is not None:
            request["title"] = str(args["title"]).strip()
        if args.get("details") is not None:
            request["details"] = str(args["details"]).strip()
        spoken = {u["id"] for u in users if any(re.search(r"\b" + re.escape(word) + r"\b", text, re.I)
                                               for word in (u["id"], u["name"]))}
        if "invitees" in args and spoken:
            allowed = spoken | set(before["invitees"])
            request["invitees"] = list(dict.fromkeys(i for i in args["invitees"] if i in allowed))
        negative_all = re.search(r"\b(?:not|don't|do not|never)\b.{0,24}\b(?:everyone|everybody|all)\b", text, re.I)
        if ALL_PEOPLE.search(text) and not negative_all:
            exclusion = re.search(r"\b(?:except|but not|other than|not)\b(.*)", text, re.I)
            excluded = set()
            if exclusion:
                excluded = {u["id"] for u in users if any(re.search(r"\b" + re.escape(word) + r"\b", exclusion.group(1), re.I)
                                                          for word in (u["id"], u["name"]))}
            request["invitees"] = [u["id"] for u in users if u["id"] not in excluded]
        known_users = {u["id"] for u in users}
        if any(i not in known_users for i in request["invitees"]):
            raise ToolInputError("Invitees must be people in the supplied directory.")
        if not request["title"] and domain:
            request["title"] = domain["title"]
        if len(request["title"]) > 80 or len(request["details"]) > 1000:
            raise ToolInputError("Keep the title under 80 characters and details under 1000.")
        if domain is None:
            if values:
                raise ToolInputError("Select the type before adding request fields.")
            return request, dates
        fields = {f["name"]: f for f in domain["request_fields"]}
        if any(k not in fields for k in values):
            raise ToolInputError("Use only fields of the selected type: " + ", ".join(fields))
        cap = _spending_cap(text)
        caps = [f for f in fields.values() if f.get("constrains") and f.get("unit") == "usd"]
        if cap is not None and len(caps) == 1:
            values[caps[0]["name"]] = cap
            request["values"][caps[0]["name"]] = cap
        date_only = set(args.get("date_only") or [])
        if any(k not in fields or fields[k]["type"] != "datetime" for k in date_only):
            raise ToolInputError("date_only must name date fields of the selected type.")
        for name, value in values.items():
            f = fields[name]
            if value is None or value == []:
                if name in before["values"]:
                    request["values"][name] = before["values"][name]
                else:
                    request["values"].pop(name, None)
                continue
            if f["type"] == "datetime" and value is not None:
                is_date = name in date_only or bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value)))
                if name in dates and value == before["values"].get(name) and not CLOCK.search(text):
                    is_date = True
                if is_date and name in dates and value == before["values"].get(name) and "T" in str(value):
                    request["values"][name] = value
                else:
                    request["values"][name] = _time_value(value, ZoneInfo(request["timezone"]), is_date,
                                                           f.get("role") == "window_latest")
                if is_date:
                    dates.add(name)
                else:
                    dates.discard(name)
            if f["type"] == "number" and f.get("unit") == "usd" and value is not None:
                if not _number_mentioned(value, owner_text):
                    if f.get("sets"):
                        request["values"][name] = None
                    else:
                        request["values"].pop(name, None)
            if f.get("prices") and isinstance(value, list):
                prior = {c["value"]: c.get("price") for c in before["values"].get(name, []) if isinstance(c, dict)}
                caps = {request["values"].get(r["name"]) for r in fields.values()
                        if r.get("constrains", {}).get("field") == f["prices"]}
                quotes = args.get("price_quotes") or {}
                for choice in request["values"][name]:
                    if not isinstance(choice, dict):
                        continue
                    price = choice.get("price")
                    quote = quotes.get(choice.get("value"), "")
                    trusted = (isinstance(quote, str) and quote and quote.lower() in owner_text.lower()
                               and str(choice.get("value", "")).lower() in quote.lower()
                               and _number_mentioned(price, quote))
                    if price is not None and prior.get(choice.get("value")) != price:
                        if not trusted or (price in caps and not re.search(r"\b(cost|costs|price|priced|estimate|estimated)\b", quote, re.I)):
                            choice["price"] = None
                    choice.setdefault("price", None)
        bounds = _date_bounds(text, now)
        if bounds and not CLOCK.search(text):
            for role, day in (("window_earliest", bounds[0]), ("window_latest", bounds[1])):
                f = next((f for f in fields.values() if f.get("role") == role), None)
                if f:
                    request["values"][f["name"]] = _time_value(day.isoformat(), ZoneInfo(request["timezone"]), True,
                                                               role == "window_latest")
                    dates.add(f["name"])
        for f in fields.values():
            if f.get("required") and f["type"] == "number" and f.get("unit") == "usd" and f.get("sets"):
                request["values"].setdefault(f["name"], None)
        problems = request_errors(domain, request, partial=True, now=now)
        if problems:
            raise ToolInputError("; ".join(problems[:6]))
        return request, dates

    async def reply(self, draft_id: str | None, text: str, users: list[dict]) -> dict:
        async with self._lock:
            return await self._reply(draft_id, text[:MAX_MESSAGE_CHARS], users)

    async def _reply(self, draft_id: str | None, text: str, users: list[dict]) -> dict:
        draft_id = draft_id if draft_id and draft_id.isalnum() and len(draft_id) <= 64 else uuid.uuid4().hex[:12]
        zone = ZoneInfo(self.profile["timezone"])
        now = current_time(zone)
        history = self.transcript(draft_id)
        request = self.latest(draft_id) or {"domain": None, "title": "", "timezone": zone.key,
                                          "values": {}, "details": "", "invitees": []}
        dates = set(next((e.get("date_only", []) for e in reversed(history) if e.get("request")), []))
        self._append(draft_id, {"role": "owner", "text": text, "at": time.time()})
        others = [u for u in users if u["id"] != self.profile["id"]]
        owner_text = "\n".join([*(e["text"] for e in history if e["role"] == "owner"), text])
        submitted = {}

        def update_draft(args: dict) -> dict:
            candidate, date_fields = self._patch(request, dates, args, text, owner_text, others, now)
            problems = request_problems(candidate, self.domains, {u["id"] for u in others}, now)
            missing = _missing(candidate, self.domains.get(candidate.get("domain")), problems)
            ready = not problems
            answer = _summary(candidate, self.domains[candidate["domain"]], date_fields, others) if ready else _question(missing, self.domains.get(candidate.get("domain")))
            submitted.update(request=candidate, date_only=sorted(date_fields), ready=ready, missing=missing, reply=answer)
            return submitted

        tool = Tool("update_draft", "Save the current partial group draft and one short reply; no group is created.",
                    {"type": "object", "additionalProperties": False, "properties": {
                        "domain": {"type": "string", "enum": sorted(self.domains)},
                        "title": {"type": "string"}, "details": {"type": "string"},
                        "values": {"type": "object", "description": "Only supplied facts, using the selected type's request fields. Unknown prices are null."},
                        "invitees": {"type": "array", "items": {"type": "string", "enum": [u["id"] for u in others]}},
                        "clear_fields": {"type": "array", "items": {"type": "string"}},
                        "date_only": {"type": "array", "items": {"type": "string"}},
                        "price_quotes": {"type": "object", "additionalProperties": {"type": "string"}}}}, update_draft)
        system = SYSTEM_PROMPT.format(name=self.profile["name"], now=now, days=next_days(now), zone=zone.key,
                                      types=describe_types(self.domains), users=json.dumps(others),
                                      draft=json.dumps({"request": request, "date_only": sorted(dates)}))
        messages = [{"role": "system", "content": system},
                    *({"role": "user" if e["role"] == "owner" else "assistant", "content": e["text"] or "Draft updated."}
                      for e in history[-16:]), {"role": "user", "content": text}]
        try:
            await build_tool_loop(self.model, [tool], finish_tool="update_draft").ainvoke({"messages": messages})
        except Exception:
            submitted = {}
        if not submitted:
            problems = request_problems(request, self.domains, {u["id"] for u in others}, now)
            submitted = {"request": request, "date_only": sorted(dates), "ready": False,
                         "missing": _missing(request, self.domains.get(request.get("domain")), problems) or ["Request details"],
                         "reply": "I could not update the draft. Please try that message again."}
        self._append(draft_id, {"role": "intake", "text": submitted["reply"], "request": submitted["request"],
                                "date_only": submitted["date_only"], "ready": submitted["ready"],
                                "missing": submitted["missing"], "at": time.time()})
        return {"draft_id": draft_id, **submitted}

    def latest(self, draft_id: str) -> dict | None:
        return next((e["request"] for e in reversed(self.transcript(draft_id)) if e.get("request")), None)
