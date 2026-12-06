"""Private group setup: maintain a validated draft without creating a group or changing owner records."""

import asyncio
import copy
import json
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from pydantic_ai import ModelRetry

from representative.agent.intake_drafts import IntakeDrafts
from representative.agent.intake_updates import (
    CLOCK, NO_PEOPLE_CHANGES, _date_bounds, apply_draft_patch, relative_day,
)
from representative.agent.intake_review import (
    describe_contract, request_problems, open_fields, _missing, _question, _summary,
)
from representative.agent.intake_research import IntakeResearch
from representative.agent.loop import Tool, ToolInputError
from representative.agent.owner_inputs import next_days
from representative.agent.progress import Progress
from representative.models.client import owner_turn, usage_scope
from representative.models.structured import structured_result
from schemas.requests import (
    CONTEXT_EDITS_SCHEMA, quoted_duration, request_errors, request_values_schema, resolved_title,
)
from schemas.model_output import without_placeholders
from schemas.timezones import explicit_zone
from schemas.research import mark_owner_prices, public_sources, search_off_reply
from shared.web_search import Tavily

MAX_MESSAGE_CHARS = 2000
TURN_SECONDS = 45
SEARCH_SECONDS = 60  # a web search, its page reads and the option extraction, on top of the turn
STARTERS = {
    "plan": "What would you like to plan, and who's joining?",
    "ideas": "What would you like ideas for?",
    "check": "Check my plans and tell me their current status.",
}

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
- When the owner supplies alternative dates or sessions, keep their actual dates, times and preference order as public requirements in details unless canonical fields already preserve every alternative. A phrase such as "the listed dates" loses those values. The window must cover all allowed alternatives; setup never selects one session for the group. Adding clocks to a saved multi-day window keeps its dates unless the owner changes those dates.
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


class Intake:
    """Maintain a private reviewed group request; only the authenticated submission path creates a group."""

    def __init__(self, profile: dict, domains: dict[str, dict], model, transcripts_dir: Path):
        self.profile = profile
        self.domains = domains
        self.model = model
        self.dir = transcripts_dir
        self.dir.mkdir(exist_ok=True)
        self.drafts = IntakeDrafts(self.dir, profile["id"])
        self._lock = asyncio.Lock()
        self.search = Tavily(self.dir.parent / "web_search.sqlite")
        self.progress = Progress()

    def transcript(self, draft_id: str) -> list[dict]:
        return self.drafts.transcript(draft_id)

    def _append(self, draft_id: str, entry: dict):
        self.drafts.append(draft_id, entry)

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
        self.drafts.link_group(group_id, draft_id)


    def has_planning_chat(self, group_id: str) -> bool:
        return self.drafts.has_planning_chat(group_id)

    def planning_chat(self, group_id: str) -> list[dict]:
        return self.drafts.planning_chat(group_id)

    def seed_group(self, view: dict) -> dict:
        return self.drafts.seed_group(view)

    def _patch(self, before: dict, dates: set[str], args: dict, text: str, owner_text: str,
               users: list[dict], now: datetime, clock_zone: ZoneInfo | None = None, *, expected_amount_fields=()) -> tuple[dict, set[str]]:
        return apply_draft_patch(self.domains, before, dates, args, text, owner_text, users, now, clock_zone,
                                 expected_amount_fields=expected_amount_fields)

    async def reply(self, draft_id: str | None, text: str, users: list[dict], *, request: dict | None = None,
                    date_only: list[str] = (), operation_id: str | None = None, web_search: bool = False) -> dict:
        draft_id = draft_id if draft_id and draft_id.isalnum() and len(draft_id) <= 64 else uuid.uuid4().hex[:12]
        async with self._lock:
            self.progress.step(operation_id, "Reading your message")
            try:
                with usage_scope(operation=operation_id), owner_turn(operation_id):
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
            # A clarification holds back readiness only when facts changed; a question about a ready setup keeps it.
            ready = ready and not (research_turn["clarification"] and not (previous.get("ready") and candidate == request))
            progressed = any(candidate.get(key) != request.get(key)
                             for key in ("values", "invitees", "title", "details"))
            if previous and not progressed and args.get("action") == "continue" and not explanation and not asked_search and not switched_on:
                raise ToolInputError("This turn makes no conversational progress. Answer the owner's actual question or give a necessary clarification in question_answer. For an acknowledgment, give a brief reply; for a request to see the setup, use action review. Do not substitute a saved-draft summary for an informational answer.")
            misplaced = candidate.get("details") != request.get("details") and any(
                f["name"] in pending and f["type"] == "string" and not candidate["values"].get(f["name"]) for f in fields)
            # A go-ahead on the unchanged ready review leaves an optional follow-up unanswered.
            confirming = previous.get("ready") and args.get("action") == "submit" and candidate == request
            if (previous and pending and not asked_search and not switched_on and (not progressed or misplaced)
                    and not explanation and not confirming):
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
        research = IntakeResearch(self.domains, self.model, self.search, self._append, self.progress)
        submitted = await research.apply(submitted, request, others, now, web_search, research_turn, draft_id, operation_id)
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
        return self.drafts.latest(draft_id)
