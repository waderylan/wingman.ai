"""Private group setup: maintain a validated draft without creating a group or changing owner records."""

import asyncio
import copy
import hashlib
import json
import re
import time
import uuid
from datetime import date, datetime, time as day_time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from pydantic_ai import ModelRetry

from representative.agent.loop import Tool, ToolInputError, build_tool_loop
from representative.agent.owner_chat import next_days
from representative.agent.progress import Progress
from representative.json_files import write_json
from representative.models.client import usage_scope
from representative.models.structured import structured_result
from schemas.validation import validation_errors
from schemas.requests import (
    CONTEXT_EDITS_SCHEMA, apply_context_edits, fixed_values, quoted_duration, request_errors, request_values_schema, resolved_title,
    supplied_price_quote, supplied_total_quote,
)
from schemas.model_output import without_placeholders
from schemas.proposals import field_applies
from schemas.timezones import explicit_zone
from schemas.research import merge_options, prepare_research, validate_research, mark_owner_prices, public_sources, search_off_reply
from shared.web_search import Tavily, SearchUnavailable, discover_options

MAX_MESSAGE_CHARS = 2000
DRAFT_ID = re.compile(r"[A-Za-z0-9]{1,32}")
NO_PEOPLE_CHANGES = {"add": [], "remove": []}
TURN_SECONDS = 45
SEARCH_SECONDS = 60  # a web search, its page reads and the option extraction, on top of the turn
STARTERS = {
    "plan": "What would you like to plan, and who's joining?",
    "ideas": "What would you like ideas for?",
    "check": "Check my plans and tell me their current status.",
}
CLOCK = re.compile(r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm)\b|\b\d{1,2}:\d{2}\b|\b(?:noon|midnight)\b|\b(?:at|between|from)\s+\d{1,2}(?::\d{2})?(?![\d/])\b", re.I)
DATE_RANGE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\s*(?:-|\u2013|\u2014|to)\s*(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b")
EXPLICIT_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}(?:/\d{4})?\b|\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2}\b", re.I)
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
WEEKDAY = re.compile(r"\b(" + "|".join(WEEKDAYS) + r")\b", re.I)
RELATIVE_DAY = re.compile(r"\b(day after tomorrow|tomorrow|today)\b", re.I)

SYSTEM_PROMPT = """You help {name}{simulated} describe a group plan in ordinary language.
Now: {now:%A %Y-%m-%d %H:%M} in {zone}. Upcoming dates: {days}.
The current message's unambiguous relative date resolves to {relative_date}. A next weekday is strictly after today; the same weekday means seven days later. Explicit calendar dates take precedence.
The owner's requested clock timezone is {clock_zone}. For a changed clock time, return the local wall-clock in {clock_zone}, without an offset; code converts it to the owner's storage timezone {zone}. Preserve unchanged timestamps exactly.
The canonical plan contract follows. These are reusable commitments, not a taxonomy of activities. Read field descriptions, roles, units and relationships together.
{types}
People (the owner is already organizer and never an invitee): {users}
Current private setup task, including the exact pending question and fields it asks for:
{draft}
Rules:
- Understand the owner's actual goal, including unfamiliar activities. Preserve activity-specific requirements as ordinary public context in details; no activity needs a new category, template or technical specification.
- Call update_draft once every turn, including when information is incomplete. Patch only facts the owner supplied or clear interpretations of their words. Omitted fields retain their prior values; use clear_fields only when the owner removes a fact. Never select people merely because they appear in the directory.
- Return typed values only for facts added or corrected by this message, interpreting short replies using the conversation and pending question. Omit unchanged fields; the saved draft preserves them. The canonical draft is authoritative when older conversation contains superseded facts.
- A short answer fills the pending fields. Put an activity or subject in its configured decision field, not only in details. A single date without a clock fills both window bounds with that same inclusive YYYY-MM-DD value.
- Priced option lists contain actual named alternatives to compare, not an activity description or private arrangement. Put criteria in preferences and actual arrangements in details. A short location answer supplies area.
- Web search is {search} for this setup. Only the owner's web search switch changes it; you cannot. Set search_requested true when this message asks to search the web, or to find or check real places, options, prices or public facts. Search is optional: while it is off, plan from what the owner says, keep suggestions general, never claim to search or name unverified venues, and do not require a location or named options.
- suggest_search is true only when web search is off and this message needs real places, options, prices or public facts that a search would find; the application then tells the owner how to turn it on. False for plans the owner can make from what they know.
- Distinguish the place an activity happens from the timezone used for its clocks. A city used only to specify a clock timezone does not supply a search area. Ask for an area only when local discovery needs one; online or global resources need none. Never infer a destination from the profile timezone.
- Keep money per person when its field says per person. A budget is a ceiling, never a destination's cost. Priced choices are {{"value": name, "price": null}} unless the owner actually supplies an estimated price for that choice. Never invent a zero, optional cap, fee, price, duration or time.
- When supplying a known choice price, put an exact owner quote mentioning that choice and amount in price_quotes, keyed by the choice name. Leave unknown prices null. Required fixed fees not stated by the owner are null too; they do not need another setup question.
- The activity length is separate from the availability window: one hour within a three-hour window has a one-hour duration. Never derive duration from the window bounds. When adding or changing duration, copy its exact stated length and unit into duration_quote; code converts that quote into the configured unit. When optional and unspecified, omit duration and let the coordinator propose it.
- A request's spending scope records an actual owner-fixed instruction, not an interpretation to freeze. Store no_required_spending when the owner excludes paid commitments, without inventing a zero price; ordinary existing-resource plans need no price question. Omit a scope the owner has not fixed. The concrete proposal declares required spending or unresolved applicability. Keep unknown mandatory fees in context; a budget never supplies a price. Update dependent facts when new information resolves them.
- Resolve relative days from the calendar above. For dates without a chosen time, write YYYY-MM-DD and list that field in date_only. The latest date is inclusive. Internal exact times are wall-clock values in {zone}; the application supplies the offset. Never ask the owner for ISO timestamps or timezone syntax.
- Interpret membership from the complete invitation request, including exclusions. Use people_changes.add/remove only for people the current owner actually adds/removes; empty add/remove lists preserve every saved person. Never restate the whole list as a replacement. Statements about an audience or accessibility do not invite people. Keep the owner's intended subset and use only directory IDs.
- The application names a plan from its activity. Set rename_title true and supply title only when the owner explicitly asks to name or rename it; otherwise rename_title is false and title is null. The current custom title is authoritative and unrelated corrections preserve it. Preserve saved untyped arrangements through sparse context_edits. [] retains them exactly. Add new arrangements with before empty; replace/remove only the smallest exact saved substring the current owner changes. Do not rewrite the whole context for a typed correction, ordinary question or confirmation. Keep unrelated arrangements, and do not duplicate canonical dates, length, people, amounts or activity in context. New independent arrangements may use separate lines.
- The current task's starter records the owner's initial goal, not a fixed activity or script. For ideas, put two or three brief, complete suggestions in question_answer, or ask one consequential clarification when there is not enough context. Begin directly with the approaches; omit a preamble and concluding assurances. Suggestions remain possibilities until the owner selects them; do not record them as owner-supplied choices, prices or fixed commitments. Discuss cost only when the owner supplies a total or clearly label it as an unverified estimate; a cap alone cannot establish that a suggestion fits the budget.
- The application generates draft summaries and reports creation from actual results. Use action answer and question_answer for an actual informational answer or brief acknowledgment without new facts. An answer may accompany fact updates when this message also asks an informational question. Requested ideas and necessary clarification also use question_answer. Leave it empty for ordinary fact updates, review and submit; do not restate dates or acknowledge execution. Never say people were invited, a group was created, or an action is happening. Never return standalone prose instead of the tool result.
- If the owner asks a question, return its concise answer in question_answer while retaining the draft. If their answer is ambiguous, ask a specific clarification there. Do not use question_answer to avoid applying facts they supplied.
- A turn without changed facts must answer the current question or briefly acknowledge the message using action answer. Use action review when the owner asks to see the saved setup; do not answer an informational question with the generic draft summary.
- action describes the owner's current intent: continue saves facts, answer responds to a real question (and may update facts), review shows the setup, and submit confirms the unchanged ready setup. Changes plus a request to send use continue and save the updated review first. A submission must omit all typed/context mutations. A discussion, hypothetical, negation or quoted instruction is not submission. Never claim the group exists or people are invited; the application performs the action. The application shows the compact review and next action when ready.
- needs_clarification is true only when an unresolved ambiguity requires an answer before proceeding. A question offering the next step is not a missing fact. Optional questions never block a ready review.
- follow_up: when follow_up_allowed is true and this turn makes the setup ready, ask one short question about the single open field (from open_fields) whose answer would most change the plan for this particular activity; word it in the activity's own terms. When web search is on, ask what the search needs: area first, then preferences. When it is off, ask only what the owner alone knows, such as preferences, places they already have in mind or a budget; ask for area only when they named places. Otherwise follow_up is null. The ready review still shows; the owner may answer or set up the group.
- When asking about a request field, put its name in question_fields so the next short answer has a saved field context. A bare amount supplies a price only when answering a question about that price.
- Setup has no owner-write tools and creates no group. The owner reviews before Create.
"""


def current_time(zone: ZoneInfo) -> datetime:
    return datetime.now(zone)


def describe_contract(domains: dict[str, dict]) -> str:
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
               for n, scale in re.findall(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(?:\s*(k|thousand))?(?!\w|\.\d)", texts, re.I)]
    return value in numbers


def _spending_cap(text: str) -> float | None:
    amount = r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*(k|thousand)?"
    patterns = [r"\b(?:budget|cap|limit|up to|no more than|maximum|max|under)\b[^0-9$.;\n]{0,24}\$?\s*" + amount]
    found = []
    for pattern in patterns:
        for match in re.finditer(pattern, text, re.I):
            if re.search(r"\b(?:no|without|not)\s+(?:(?:a|any|budget)\s+)?$", text[max(0, match.start() - 24):match.start()], re.I):
                continue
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
        friday = now.date() + timedelta(days=(4 - now.weekday()) % 7)
        if weekend.group(1) and weekend.group(1).lower() == "next":
            friday += timedelta(days=7)
        return friday, friday + timedelta(days=2)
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


def open_fields(request: dict, domain: dict) -> list[str]:
    """Optional facts that apply to this request and are still empty, plus details: what a follow-up may ask about.
    Length and plan terms the coordinator proposes itself are left out."""
    values, terms = request["values"], {f["name"]: f for f in domain["proposal_fields"]}
    names = [f["name"] for f in domain["request_fields"]
             if not f.get("required") and f["type"] != "datetime" and f.get("role") != "duration" and not f.get("sets")
             and values.get(f["name"]) in (None, "", [])
             and (f.get("sets") not in terms or terms[f["sets"]].get("applicable_when", {}).get("field") not in values
                  or field_applies(terms[f["sets"]], values))]
    return names + ([] if request.get("details") else ["details"])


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
    proposed = fixed_values(domain, request)
    money_fields = {f["name"]: f for f in domain["proposal_fields"] if f.get("unit") == "usd"}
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
        if first["name"] not in date_only or last["name"] not in date_only:
            dates += f", {start:%I:%M %p} to {end:%I:%M %p}"
        facts.append(dates)
    for f in domain["request_fields"]:
        value = values.get(f["name"])
        if f.get("prices") and value:
            facts.append(_join([c["value"] for c in value[:3]], "or") + (f" and {len(value) - 3} more" if len(value) > 3 else ""))
            unknown |= field_applies(money_fields[f["prices"]], proposed) and any(c["price"] is None for c in value)
        elif f.get("constrains") and value is not None:
            suffix = " per person" if "per person" in (f.get("label", "") + f["description"]).lower() else ""
            facts.append(f"up to ${value:,.0f}{suffix}")
        elif f["type"] == "list" and value:
            facts.append(_join([v.replace("_", " ") for v in value]))
        elif f.get("sets") and f.get("unit") == "usd":
            unknown |= field_applies(money_fields[f["sets"]], proposed) and value is None
            if value is not None:
                facts.append(f"${value:,.2f} per person")
    title_names_people = names and all(re.search(r"\b" + re.escape(name) + r"\b", request["title"], re.I) for name in names)
    heading = request["title"] + ("" if title_names_people else f" with {_join(names)}")
    answer = f"{heading}: {'; '.join(facts)}."
    if unknown:
        answer += " Costs remain unknown."
    return answer if len(answer) <= 500 else f"{heading} is ready to review." + (" Costs remain unknown." if unknown else "")


class Intake:
    def __init__(self, profile: dict, domains: dict[str, dict], model, transcripts_dir: Path):
        self.profile = profile
        self.domains = domains
        self.model = model
        self.dir = transcripts_dir
        self.dir.mkdir(exist_ok=True)
        self._lock = asyncio.Lock()
        self.search = Tavily(self.dir.parent / "web_search.sqlite")
        self.progress = Progress()

    def transcript(self, draft_id: str) -> list[dict]:
        path = self.dir / f"{draft_id}.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def _append(self, draft_id: str, entry: dict):
        with (self.dir / f"{draft_id}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    async def start(self, draft_id: str, starter: str) -> dict:
        if not draft_id.isalnum() or len(draft_id) > 32 or starter not in (*STARTERS, "message") or starter == "check":
            raise ToolInputError("Choose a valid planning start.")
        async with self._lock:
            history = self.transcript(draft_id)
            if history and history[0].get("starter") != starter:
                raise ToolInputError("This draft already belongs to another conversation.")
            if not history:
                opening = STARTERS.get(starter, "")
                self._append(draft_id, {"role": "intake" if opening else "start", "text": opening,
                    "starter": starter, "at": time.time()})
                history = self.transcript(draft_id)
            last = next((e for e in reversed(history) if e.get("request")), {})
            return {"draft_id": draft_id, "request": last.get("request"), "ready": last.get("ready", False),
                    "missing": last.get("missing", []), "date_only": last.get("date_only", []),
                    "entries": [e for e in history if e["role"] in ("owner", "intake")]}

    def link_group(self, group_id: str, draft_id: str):
        """Remember which setup chat created a group; the first link for a group stays."""
        links = self._links()
        if DRAFT_ID.fullmatch(draft_id) and group_id not in links:
            write_json(self.dir / "groups.json", {**links, group_id: draft_id})

    def _links(self) -> dict:
        path = self.dir / "groups.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def _planning_history(self, group_id: str) -> list[dict]:
        draft_id = self._links().get(group_id)
        history = [e for e in self.transcript(draft_id) if e["role"] in ("owner", "intake")] if draft_id else []
        return history if any(e["role"] == "owner" for e in history) else []

    def has_planning_chat(self, group_id: str) -> bool:
        return bool(self._planning_history(group_id))

    def planning_chat(self, group_id: str) -> list[dict]:
        """The owner's setup messages and the replies to them, as the setup chat shows them."""
        return [{"role": e["role"], "text": e["text"], "at": e.get("at"),
                 **({"parts": e["parts"]} if e.get("parts") else {}),
                 "sources": public_sources(e.get("sources", []))} for e in self._planning_history(group_id)]

    def seed_group(self, view: dict) -> dict:
        """Resume the private correction draft for this request revision without changing the group."""
        group = view["group"]
        draft_id = hashlib.sha256(f"{group['id']}:{group['request_revision']}:{group.get('research_revision', 0)}:{group.get('membership_revision', 0)}".encode()).hexdigest()[:24]
        history = self.transcript(draft_id)
        if not history:
            request = {**copy.deepcopy(group["request"]), "domain": group["domain"],
                       "invitees": [m["owner_id"] for m in group["members"] if m["owner_id"] != self.profile["id"] and not m.get("withdrawn")]}
            self._append(draft_id, {"role": "intake", "text": "What should change?", "request": request,
                                    "ready": True, "missing": [], "date_only": [], "at": time.time(),
                                    "source_group_id": group["id"], "request_revision": group["request_revision"],
                                    "proposal_version": group["current_version"]})
            history = self.transcript(draft_id)
        last = next(e for e in reversed(history) if e.get("request"))
        source = history[0]
        return {"draft_id": draft_id, "request": last["request"], "ready": last["ready"],
                "missing": last.get("missing", []), "reply": last["text"],
                "sources": public_sources(last.get("sources", [])),
                "entries": [e for e in history if e["role"] in ("owner", "intake")],
                "request_revision": source["request_revision"], "research_revision": group.get("research_revision", 0)}

    def _patch(self, before: dict, dates: set[str], args: dict, text: str, owner_text: str,
               users: list[dict], now: datetime, clock_zone: ZoneInfo | None = None, *, expected_amount_fields=()) -> tuple[dict, set[str]]:
        request = copy.deepcopy(before)
        domain_id = next(iter(self.domains))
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
                if is_date:
                    dates.add(name)
                else:
                    dates.discard(name)
            if f["type"] == "number" and f.get("unit") == "usd" and value is not None:
                previous_value = before["values"].get(name)
                supported = ((supplied_total_quote(owner_text, value) or supplied_total_quote(
                    text, value, amount_expected=name in expected_amount_fields))
                             if f.get("sets") else _number_mentioned(value, owner_text))
                if previous_value != value and not supported:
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
                    alternatives = [c["value"] for c in request["values"][name] if isinstance(c, dict)]
                    if price is None and prior.get(choice.get("value")) is not None and not supplied_price_quote(
                            text, str(choice.get("value", "")), None, alternatives):
                        choice["price"] = prior[choice["value"]]
                        price = choice["price"]
                    quote = quotes.get(choice.get("value"), "")
                    direct = supplied_price_quote(owner_text, str(choice.get("value", "")), price,
                                                  alternatives)
                    trusted = (isinstance(quote, str) and quote and quote.lower() in owner_text.lower()
                               and str(choice.get("value", "")).lower() in quote.lower()
                               and _number_mentioned(price, quote))
                    trusted = trusted or bool(direct)
                    if price is not None and prior.get(choice.get("value")) != price:
                        if not trusted or (price in caps and not direct and not re.search(r"\b(cost|costs|price|priced|estimate|estimated)\b", quote, re.I)):
                            choice["price"] = None
                    choice.setdefault("price", None)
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

    async def reply(self, draft_id: str | None, text: str, users: list[dict], *, request: dict | None = None,
                    date_only: list[str] = (), operation_id: str | None = None, web_search: bool = False) -> dict:
        draft_id = draft_id if draft_id and draft_id.isalnum() and len(draft_id) <= 64 else uuid.uuid4().hex[:12]
        async with self._lock:
            self.progress.step(operation_id, "Reading your message")
            try:
                with usage_scope(operation=operation_id):
                    return await asyncio.wait_for(self._reply(draft_id, text[:MAX_MESSAGE_CHARS], users, request, date_only,
                                                              operation_id, web_search),
                                                  TURN_SECONDS + (SEARCH_SECONDS if web_search else 0))
            except TimeoutError:
                saved = next((e for e in reversed(self.transcript(draft_id)) if e.get("request")), {})
                kept = saved.get("request") or {"domain": None, "title": "", "timezone": self.profile["timezone"], "values": {}, "details": "", "invitees": []}
                result = {"request": {**kept, "web_search": web_search},
                          "date_only": saved.get("date_only", []), "ready": saved.get("ready", False),
                          "missing": saved.get("missing", []) if saved.get("ready") else ["Request details"],
                          "action": "continue", "sources": [], "retryable": True, "people_changes": NO_PEOPLE_CHANGES}
                reply = "That took too long, but your setup is saved. Try again."
                self._append(draft_id, {"role": "intake", "text": reply, **result, "operation_id": operation_id, "at": time.time()})
                return {"draft_id": draft_id, **result, "reply": reply}
            finally:
                self.progress.done(operation_id)

    async def _reply(self, draft_id: str | None, text: str, users: list[dict], baseline=None,
                     baseline_dates=(), operation_id=None, web_search=False) -> dict:
        history = self.transcript(draft_id)
        # An existing group keeps its own timezone, even when the owner's profile zone differs.
        edited = history[0]["request"] if history and history[0].get("source_group_id") else None
        zone = ZoneInfo(edited["timezone"] if edited else self.profile["timezone"])
        now = current_time(zone)
        starter = next((e["starter"] for e in history if e.get("starter")), None)
        needs_ideas = starter == "ideas" and not any(e.get("answer_provided") for e in history)
        # One optional follow-up per new plan, never while editing an existing group.
        follow_up_allowed = not any(e.get("follow_up") for e in history) and not (history and history[0].get("source_group_id"))
        search_suggested = any(e.get("suggested_search") for e in history)
        prior_owner = next((e for e in history if operation_id and e.get("operation_id") == operation_id
                            and e["role"] == "owner"), None)
        if prior_owner and prior_owner["text"] != text:
            raise ToolInputError("This message identifier already belongs to another message.")
        existing = next((e for e in reversed(history) if operation_id and e.get("operation_id") == operation_id
                         and e["role"] == "intake" and not e.get("retryable")), None)
        if existing:
            return {"draft_id": draft_id, **{k: existing[k] for k in ("request", "date_only", "ready", "missing")},
                    "action": existing.get("action", "review" if existing["ready"] else "continue"),
                    "reply": existing["text"], "sources": public_sources(existing.get("sources", [])),
                    "people_changes": existing.get("people_changes", NO_PEOPLE_CHANGES), "follow_up": existing.get("follow_up"),
                    "parts": existing.get("parts", [existing["text"]])}
        history = [e for e in history if not operation_id or e.get("operation_id") != operation_id]
        if baseline and baseline.get("domain") in self.domains:
            domain = self.domains[baseline["domain"]]
            normalized = {k: copy.deepcopy(baseline.get(k, default)) for k, default in
                          (("domain", None), ("title", ""), ("values", {}), ("details", ""), ("invitees", []))}
            normalized["timezone"] = zone.key
            normalized["web_search"] = web_search
            if "research" in baseline:
                normalized["research"] = copy.deepcopy(baseline["research"])
            problems = request_errors(domain, normalized, partial=True, now=now)
            if any(i not in {u["id"] for u in users if u["id"] != self.profile["id"]} for i in normalized["invitees"]):
                problems.append("Choose people from the directory")
            if history and history[0].get("source_group_id") and any(
                    normalized[k] != history[0]["request"][k] for k in ("domain", "timezone", "invitees")):
                problems.append("The group type, timezone and people cannot change")
            if problems:
                raise ToolInputError("; ".join(problems[:4]))
            if normalized != self.latest(draft_id):
                self._append(draft_id, {"role": "edit", "text": "", "request": normalized,
                    "date_only": list(baseline_dates), "ready": False, "missing": [], "at": time.time()})
                history = self.transcript(draft_id)
        clock_zone = explicit_zone(text) or ZoneInfo(next((e["clock_timezone"] for e in reversed(history)
                                                          if e.get("clock_timezone")), zone.key))
        saved_request = self.latest(draft_id) or {"domain": None, "title": "", "timezone": zone.key,
                                                  "values": {}, "details": "", "invitees": []}
        switched_on = web_search and not saved_request.get("web_search")
        # The owner's switch for this message; the model has no way to change it.
        request = {**saved_request, "web_search": web_search}
        dates = set(next((e.get("date_only", []) for e in reversed(history) if e.get("request")), []))
        if not prior_owner:
            self._append(draft_id, {"role": "owner", "text": text, "at": time.time(), "operation_id": operation_id})
        others = [u for u in users if u["id"] != self.profile["id"]]
        owner_text = "\n".join([*(e["text"] for e in history if e["role"] == "owner"), text])
        submitted = {}
        previous = next((e for e in reversed(history) if e.get("request")), {})
        selected = next(iter(self.domains))
        configurations = {selected: self.domains[selected]} if selected else self.domains
        fields = self.domains[selected]["request_fields"] if selected else []
        pending = previous.get("pending_fields") or [f["name"] for f in fields
            if f.get("required") and f["name"] not in request["values"]]

        values_schema = request_values_schema(self.domains[selected]) if selected else {
            "anyOf": [request_values_schema(d) for d in self.domains.values()]}
        if selected:
            values_schema["properties"] = {k: {"anyOf": [v, {"type": "null"}]}
                for k, v in values_schema["properties"].items()}

        research_turn = {"requested": False, "refused": False}

        def update_draft(args: dict) -> dict:
            args = without_placeholders(args, tool.parameters)
            wanted = bool(args.get("search_requested"))
            research_turn["requested"] = wanted and web_search
            research_turn["refused"] = wanted and not web_search
            extracted = {}
            day = relative_day(text, now)
            explicit_bounds = (_date_bounds(text, now) or ((day, day) if day else None)) if not CLOCK.search(text) else None
            bound_fields = {f["name"]: explicit_bounds[0 if f["role"] == "window_earliest" else 1].isoformat()
                            for f in fields if explicit_bounds and f.get("role") in ("window_earliest", "window_latest")}
            for name, value in args.get("values", {}).items():
                if name in bound_fields:
                    extracted[name] = bound_fields[name]
                    continue
                if value is None:
                    continue
                extracted[name] = value
            args = {**args, "values": extracted}
            length = next((field for field in fields if field.get("role") == "duration"), None)
            if length:
                name = length["name"]
                try:
                    stated = quoted_duration(args.get("duration_quote"), text, length["unit"],
                                             changed=name in extracted and extracted[name] != request["values"].get(name))
                except ValueError as exc:
                    raise ToolInputError(str(exc)) from exc
                if stated is not None:
                    extracted[name] = stated
            candidate, date_fields = self._patch(request, dates, args, text, owner_text, others, now, clock_zone,
                                                  expected_amount_fields=pending)
            try:
                candidate["title"] = resolved_title(request, candidate, args.get("title"),
                    args.get("rename_title", False), self.domains[selected]["title"])
            except ValueError as exc:
                raise ToolInputError(str(exc)) from exc
            mark_owner_prices(self.domains[selected], candidate, text)
            if previous.get("ready") and args.get("action") == "submit" and candidate != request:
                raise ToolInputError("If the owner changed facts, choose continue and save the updated review. Otherwise omit all typed/context mutations and submit the exact reviewed request.")
            if history and history[0].get("source_group_id") and any(
                    candidate[k] != history[0]["request"][k] for k in ("domain", "timezone", "invitees")):
                raise ToolInputError("The group type, timezone, and people cannot change; correct the existing request fields.")
            problems = request_problems(candidate, self.domains, {u["id"] for u in others}, now)
            missing = _missing(candidate, self.domains.get(candidate.get("domain")), problems)
            ready = not problems
            explanation = str(args.get("question_answer") or "").strip()
            is_answer = args.get("action") == "answer"
            clarifying = bool(args.get("needs_clarification"))
            if args.get("action") == "continue" and explanation and not (needs_ideas or clarifying):
                raise ToolInputError("Use action answer when question_answer answers the owner's actual question. For ordinary fact updates, clear question_answer and let the application summarize the validated setup.")
            if is_answer and not explanation:
                raise ToolInputError("Action answer requires an actual answer or brief acknowledgment in question_answer")
            if not (is_answer or clarifying or needs_ideas):
                explanation = ""
            research_turn["clarification"] = bool(args.get("needs_clarification"))
            research_turn["action"] = args.get("action", "continue")
            asked_search = research_turn["requested"] or research_turn["refused"]
            if needs_ideas and not explanation and not asked_search:
                raise ToolInputError("The owner chose Find ideas. Saving their facts alone does not answer them. "
                    "Provide concrete suggestions that fit those facts in question_answer, or ask one necessary clarification. "
                    "Preserve the supplied facts and keep suggestions separate from selected commitments and verified prices.")
            ready = ready and not research_turn["clarification"]
            progressed = any(candidate.get(key) != request.get(key)
                             for key in ("values", "invitees", "title", "details"))
            if previous and not progressed and args.get("action") == "continue" and not explanation and not asked_search and not switched_on:
                raise ToolInputError("This turn makes no conversational progress. Answer the owner's actual question or give a necessary clarification in question_answer. For an acknowledgment, give a brief reply; for a request to see the setup, use action review. Do not substitute a saved-draft summary for an informational answer.")
            misplaced = candidate.get("details") != request.get("details") and any(
                f["name"] in pending and f["type"] == "string" and not candidate["values"].get(f["name"]) for f in fields)
            if previous and pending and not asked_search and not switched_on and (not progressed or misplaced) and not explanation:
                raise ToolInputError("No requested fact was incorporated. Interpret the owner's answer to "
                    + json.dumps({"question": previous.get("text"), "pending_fields": pending})
                    + ". Put supplied subjects and dates in values. If no fact is supplied, answer the owner's question or ask a specific clarification in question_answer.")
            answer = explanation or (
                _summary(candidate, self.domains[candidate["domain"]], date_fields, others) if ready
                else _question(missing, self.domains.get(candidate.get("domain"))))
            if research_turn["refused"]:
                # Code owns this reply: the model cannot claim a search that did not run.
                answer = (_summary(candidate, self.domains[candidate["domain"]], date_fields, others)
                          if ready else _question(missing, self.domains.get(candidate.get("domain"))))
                submitted["notices"] = [search_off_reply()]
            follow_up = args.get("follow_up") or {}
            if not (follow_up_allowed and ready and not previous.get("ready") and not explanation and not research_turn["refused"]
                    and follow_up.get("field") in open_fields(candidate, self.domains[candidate["domain"]])
                    and follow_up.get("question", "").strip()):
                follow_up = {}
            submitted.update(request=candidate, date_only=sorted(date_fields), ready=ready, missing=missing, reply=answer,
                             follow_up=follow_up.get("field"), follow_up_question=follow_up.get("question", "").strip(),
                             suggested_search=bool(args.get("suggest_search")) and not web_search and not search_suggested
                             and not research_turn["refused"])
            submitted["question_fields"] = (args.get("question_fields", []) if research_turn["clarification"]
                                            else [follow_up["field"]] if follow_up and follow_up["field"] != "details" else [])
            research_turn["answer_provided"] = bool(explanation and not research_turn["clarification"])
            return submitted

        follow_up_fields = open_fields(request, self.domains.get(request.get("domain")) or next(iter(self.domains.values())))
        tool = Tool("update_draft", "Save the current partial group draft and one short reply; no group is created.",
                    {"type": "object", "additionalProperties": False,
                     "required": ["values", "search_requested", "context_edits", "duration_quote", "people_changes", "rename_title", "action", "needs_clarification"] + (["question_answer"] if needs_ideas else []), "properties": {
                        "action": {"type": "string", "enum": ["continue", "answer", "review", "submit"], "description": "continue saves facts with no prose acknowledgment; answer supplies an actual informational answer (possibly alongside facts) or brief acknowledgment; review shows setup; submit only confirms the unchanged ready setup."},
                        "needs_clarification": {"type": "boolean", "description": "True only if ambiguity needs an answer before setup can proceed; false for optional questions or offering the next action."},
                        "search_requested": {"type": "boolean", "description": "True only when this message asks to search the web or to find or check real places, options, prices or public facts."},
                        "values": values_schema,
                        "rename_title": {"type": "boolean", "description": "True only when the owner explicitly asks to name or rename the plan; false for date, time, budget, detail or activity corrections."},
                        "title": {"type": ["string", "null"], "description": "The owner's requested name when rename_title is true; otherwise null. The application generates an automatic name from activity."},
                        "context_edits": CONTEXT_EDITS_SCHEMA,
                        "duration_quote": {"type": ["string", "null"], "description": "Exact current-owner excerpt stating the activity length and unit when changing duration; otherwise null. Availability bounds are not activity length. Code converts this quote to the configured duration unit."},
                        "question_answer": {"type": "string", "description": "An actual informational answer, requested ideas, necessary clarification, or brief acknowledgement without new facts. Empty for ordinary facts, review or submit: the app renders canonical state and actual actions. Never claim creation, invitations or execution. Apply supplied facts in the same turn."},
                        "question_fields": {"type": "array", "items": {"type": "string", "enum": [f["name"] for f in fields]}},
                        "suggest_search": {"type": "boolean", "description": "True only when web search is off and this message needs real places, options, prices or public facts a search would find."},
                        "follow_up": {"type": ["object", "null"], "additionalProperties": False, "required": ["field", "question"],
                            "description": "One optional question when follow_up_allowed is true and the setup becomes ready; otherwise null.",
                            "properties": {"field": {"type": "string", "enum": follow_up_fields or ["details"]},
                                           "question": {"type": "string", "maxLength": 160}}},
                        "people_changes": {"type": "object", "additionalProperties": False, "required": ["add", "remove"],
                            "description": "Only people added/removed by this message. Empty lists retain every saved person; do not restate or clear the whole list for unrelated changes.",
                            "properties": {key: {"type": "array", "maxItems": 10, "uniqueItems": True,
                                "items": {"type": "string", "enum": [u["id"] for u in others]}} for key in ("add", "remove")}},
                        "clear_fields": {"type": "array", "items": {"type": "string"}},
                        "date_only": {"type": "array", "description": "Names of date fields supplied WITHOUT any clock time. Use [] when the owner gives a time window or the draft already has precise times. Never mark a timestamp with an owner-supplied clock time as date-only.", "items": {"type": "string", "enum": sorted({
                            f["name"] for d in self.domains.values() for f in d["request_fields"] if f["type"] == "datetime"})}},
                        "price_quotes": {"type": "object", "description": "Key by option name. Copy the exact owner price assertion including that option and its stated amount; a ceiling supplies no price. Never use numeric values here.",
                                         "additionalProperties": {"type": "string"}}}}, update_draft)
        interpreted_request = copy.deepcopy(request)
        for f in fields:
            if f["name"] in dates and interpreted_request["values"].get(f["name"]):
                at = datetime.fromisoformat(interpreted_request["values"][f["name"]]).astimezone(zone)
                if f.get("role") == "window_latest":
                    at -= timedelta(microseconds=1)
                interpreted_request["values"][f["name"]] = at.date().isoformat()
        system = SYSTEM_PROMPT.format(name=self.profile["name"], simulated=" (a simulated user)" if self.profile.get("simulated") else "", now=now, days=next_days(now), zone=zone.key,
                                      search="on" if web_search else "off",
                                      relative_date=relative_day(text, now.astimezone(explicit_zone(text) or zone)),
                                      clock_zone=clock_zone.key,
                                      types=describe_contract(configurations), users=json.dumps(others),
                                      draft=json.dumps({"starter": starter, "ideas_pending": needs_ideas,
                                                        "request": interpreted_request, "date_only": sorted(dates),
                                                        "pending_question": previous.get("text"), "pending_fields": pending,
                                                        "follow_up_allowed": follow_up_allowed,
                                                        "open_fields": follow_up_fields}))
        messages = [{"role": "system", "content": system}]
        messages += [{"role": "user" if e["role"] == "owner" else "assistant", "content": e["text"]}
                     for e in history if e["role"] in ("owner", "intake")][-8:]
        messages.append({"role": "user", "content": text})
        def validate(output):
            try:
                return update_draft(output)
            except ToolInputError as exc:
                self._append(draft_id, {"role": "rejection", "error": str(exc), "operation_id": operation_id, "at": time.time()})
                self.progress.step(operation_id, "Checking that again")
                raise ModelRetry(str(exc)) from exc

        def observe(arguments, parse_error):
            self._append(draft_id, {"role": "interpretation", "arguments": arguments,
                                    "parse_error": parse_error, "at": time.time()})
        try:
            await structured_result(self.model, messages, name=tool.name, description=tool.description,
                                    schema=tool.parameters, validate=validate, observe=observe)
        except Exception:
            submitted = {}
        if not submitted:
            research_turn["answer_provided"] = False
            problems = request_problems(request, self.domains, {u["id"] for u in others}, now)
            # A failed turn changes nothing: the last good review stays available.
            submitted = {"request": request, "date_only": sorted(dates), "ready": bool(previous.get("ready")),
                         "retryable": True,
                         "missing": [] if previous.get("ready") else
                                    _missing(request, self.domains.get(request.get("domain")), problems) or ["Request details"],
                         "reply": "Couldn't update the draft. Try that message again."}
        candidate = submitted["request"]
        submitted["sources"] = []
        domain = self.domains.get(candidate.get("domain"), {})
        config = domain.get("research")
        if config and web_search and not research_turn.get("clarification") and not submitted.get("retryable"):
            unsearched = "criteria" not in candidate.get("research", {})
            candidate = prepare_research(domain, candidate)
            submitted["request"] = candidate
            research = candidate["research"]
            context = candidate["values"].get(config["context_field"])
            needs_discovery = not config["choices_field"] or not candidate["values"].get(config["choices_field"])
            if not context and needs_discovery:
                field = next(f for f in domain["request_fields"] if f["name"] == config["context_field"])
                submitted.update(ready=False, reply=_question([field["label"]], domain), missing=[field["label"]])
            elif context and (candidate["values"] != request["values"] or research_turn["requested"] or unsearched):
                async def complete_json(messages, schema):
                    tool = Tool("research_options", "Extract source-grounded options", schema, lambda x: x)
                    result = await build_tool_loop(self.model, [tool], tool.name, max_turns=3).ainvoke({"messages": messages})
                    self._append(draft_id, {"role": "research_trace", "messages": result["messages"], "at": time.time()})
                    if result.get("result") is None:
                        raise SearchUnavailable("The source results could not be read")
                    return result["result"]
                try:
                    self.progress.step(operation_id, "Preparing the search")
                    found = await discover_options(self.search, domain, candidate, complete_json,
                                                   lambda label: self.progress.step(operation_id, label))
                    if config["choices_field"]:
                        current = candidate["values"].get(config["choices_field"], [])
                        candidate["values"][config["choices_field"]] = merge_options(current, found["choices"], research)
                    research["sources"] = (research.get("sources", []) + found["sources"])[-30:]
                    research["status"] = found["status"]
                    validate_research(research)
                    submitted["sources"] = public_sources(found["sources"])
                    problems = request_problems(candidate, self.domains, {u["id"] for u in others}, now)
                    ready = not problems and bool(found["sources"])
                    submitted.update(ready=ready, missing=_missing(candidate, domain, problems),
                        reply=(_summary(candidate, domain, set(submitted["date_only"]), others) if ready else
                               found["question"] or _question(_missing(candidate, domain, problems), domain) or
                               "I couldn't find matching options. Which area or preference should change?"))
                    research_turn["answer_provided"] = bool(found["choices"])
                    if ready and found["status"] == "partial":
                        submitted.setdefault("notices", []).append("Some source pages couldn't be checked.")
                except (SearchUnavailable, ValueError):
                    research_turn["answer_provided"] = False
                    submitted.update(ready=False, retryable=True, sources=[], reply="Couldn't finish the search. Your details are saved. Try again, or name a place.")
        submitted["action"] = "continue"
        if submitted["ready"]:
            unchanged_review = previous.get("ready") and submitted["request"] == request and not research_turn["requested"]
            unchanged_review = unchanged_review and not research_turn["refused"]
            submitted["action"] = "submit" if research_turn.get("action") == "submit" and unchanged_review else "review"
        current_domain = self.domains.get(submitted["request"].get("domain"))
        pending_fields = [f["name"] for f in (current_domain or {}).get("request_fields", [])
                          if f.get("label") in submitted["missing"] or
                          (f.get("required") and f["name"] not in submitted["request"]["values"]
                           and not submitted["request"].get("web_search"))]
        pending_fields = list(dict.fromkeys(pending_fields + submitted.pop("question_fields", [])))
        question = submitted.pop("follow_up_question", "")
        suggested_search = submitted.pop("suggested_search", False)
        # The reply goes out as separate messages: what changed, what it asks, then side notes.
        parts = [submitted["reply"]]
        if question and submitted["ready"]:
            parts.append(question)
        elif question:
            submitted["follow_up"] = None
        parts += submitted.pop("notices", []) + (["Turn on web search to find options."] if suggested_search else [])
        submitted.update(reply=" ".join(parts), parts=parts)
        # The browser applies these to the person's current list rather than replacing it.
        final = submitted["request"]["invitees"]
        submitted["people_changes"] = {"add": [i for i in final if i not in request["invitees"]],
                                       "remove": [i for i in request["invitees"] if i not in final]}
        self._append(draft_id, {"role": "intake", "text": submitted["reply"], "parts": parts, "request": submitted["request"],
                                "action": submitted["action"],
                                "sources": submitted["sources"],
                                "answer_provided": research_turn.get("answer_provided", False),
                                "retryable": submitted.get("retryable", False),
                                "operation_id": operation_id,
                                "people_changes": submitted["people_changes"],
                                "follow_up": submitted.get("follow_up"),
                                "suggested_search": suggested_search,
                                "pending_fields": pending_fields,
                                "date_only": submitted["date_only"], "ready": submitted["ready"],
                                "clock_timezone": clock_zone.key,
                                "missing": submitted["missing"], "at": time.time()})
        return {"draft_id": draft_id, **submitted}

    def latest(self, draft_id: str) -> dict | None:
        return next((e["request"] for e in reversed(self.transcript(draft_id)) if e.get("request")), None)
