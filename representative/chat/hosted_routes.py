"""The hosted part of an owner's app: the personal records (calendar, notes, rules, sharing), private chat, private
questions, lockouts, must-have confirmations and account setup. A connected account's app has none of these."""

import asyncio
import inspect
import uuid
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from representative.agent.intake import STARTERS
from representative.agent.loop import ToolInputError
from representative.agent.membership import Membership
from representative.agent.owner_chat import OwnerChat
from representative.agent.owner_inputs import owner_time
from representative.agent.owner_writes import OwnerWrites
from representative.agent.private_evidence import NOTE_CHOICES, NOTE_CONFLICT
from representative.chat.api import Message, Start
from representative.chat.setup_routes import add_setup_routes
from representative.disclosure.gate import load_grants
from representative.disclosure.probing import RequestLedger
from schemas.validation import validation_errors
from representative.tools import preferences
from representative.tools.calendar import repeat_rule
from representative.tools.nextcloud import MissingRecord

MAX_CALENDAR_DAYS = 62


def api_time(value: str, zone: ZoneInfo):
    try:
        return owner_time(value, zone, trust_offset=True)
    except ToolInputError:
        raise HTTPException(422, "Use a valid date and time")


class RepeatBody(BaseModel):
    days: list[str] = Field(max_length=7)
    until: str | None = Field(default=None, max_length=10)


class EventBody(BaseModel):
    id: str | None = Field(default=None, pattern="^[A-Za-z0-9-]{8,64}$")
    summary: str | None = Field(default=None, min_length=1, max_length=200)
    start: str | None = Field(default=None, max_length=64)
    end: str | None = Field(default=None, max_length=64)
    tentative: bool | None = None
    repeat: RepeatBody | None = None
    etag: str | None = Field(default=None, max_length=200)

    def repeat_or_none(self) -> dict | None:
        try:
            return repeat_rule(self.repeat.days, self.repeat.until) if self.repeat else None
        except ValueError as exc:
            raise HTTPException(422, str(exc))


class NoteBody(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str = Field(default="", max_length=100_000)
    etag: str | None = Field(default=None, max_length=200)
    operation_id: str | None = Field(default=None, pattern="^[A-Za-z0-9-]{8,64}$")


class RuleBody(BaseModel):
    rule: dict
    revision: int


class Choice(BaseModel):
    choice: str


class Sharing(BaseModel):
    reasons: bool
    availability: bool
    limits: list[str] = Field(max_length=20)


class Operations(BaseModel):
    operations: list[str] = Field(max_length=40)


def public_question(q: dict) -> dict:
    return {k: q.get(k) for k in ("id", "kind", "group_id", "proposal_id", "field", "question")}


class Hosted:
    representative = {"kind": "hosted", "name": None, "chat": True}

    def __init__(self, profile: dict, coordinator, membership: Membership, writes: OwnerWrites, chat: OwnerChat,
                 ledger: RequestLedger, commitments=None, private_evaluation=None, worker=None, setup=None):
        self.profile = profile
        self.coordinator = coordinator
        self.membership = membership
        self.writes = writes
        self.chat = chat
        self.ledger = ledger
        self.commitments = commitments
        self.private_evaluation = private_evaluation
        self.worker = worker
        self.setup = setup
        chat.coordinator = coordinator
        chat.private_evaluation = private_evaluation
        chat.owner_questions = lambda: [public_question(q) for q in self.questions()]
        chat.answer_question = self.answer_question

    def questions(self, group_id=None) -> list[dict]:
        if not self.worker or not self.worker.evidence:
            return []
        grants = load_grants(self.membership.grants_path)
        return [q for q in self.worker.evidence.questions(group_id) if not grants.get(q["group_id"], {}).get("revoked")]

    async def answer_question(self, question_id: str, text: str):
        if not text.strip():
            raise ToolInputError("An answer is required")
        question = next((q for q in self.questions() if q["id"] == question_id), None)
        if not question:
            raise ToolInputError("This question is unavailable or already answered")
        view = await self.coordinator.group(question["group_id"])
        group = view["group"]
        proposal = next((p for p in view["proposals"] if p["id"] == group["current_proposal_id"]), None)
        choosing = question.get("kind") == NOTE_CONFLICT
        if choosing and text.strip() not in NOTE_CHOICES:
            raise ToolInputError("Choose “It's fine this time” or “Doesn't work for me” on the group page")
        fingerprint = None if choosing else await asyncio.to_thread(
            self.worker.inputs_fingerprint, question["request"], include_answers=False)
        grant = load_grants(self.membership.grants_path).get(question["group_id"])
        if (not grant or grant.get("revoked") or not proposal or group["state"] in ("Agreed", "Closed")
                or proposal["id"] != question["proposal_id"]
                or proposal["terms"] != question["request"]["terms"]
                or fingerprint != question["fingerprint"]):
            raise ToolInputError("The plan or your information changed; review the current question")
        self.worker.evidence.answer(question_id, text)
        notices = await self.writes.notifier.context_changed()
        return {"saved": True, "kind": "question", "action": "answered", "title": question["question"],
                "group_id": question["group_id"], "notices": notices, "evaluation_input": False,
                "record": {"id": question_id, "group_id": question["group_id"]}}

    async def home_extras(self, groups: list[dict]) -> dict:
        titles = {g["id"]: g["title"] for g in groups}
        return {"questions": [public_question(q) for q in self.questions() if any(
                    g["id"] == q["group_id"] and g["current_proposal_id"] == q["proposal_id"] for g in groups)],
                "calendar_sync": self.commitments.status() if self.commitments else {},
                "confirmations": await self.writes.pending_confirmations(),
                "lockouts": [{"group_id": g, "title": titles.get(g, g)} for g in self.ledger.locked_groups()]}

    async def group_extras(self, group_id: str, proposal_id: str | None) -> dict:
        extras = {"owner_questions": [public_question(q) for q in self.questions(group_id)
                                      if q["proposal_id"] == proposal_id]}
        if self.private_evaluation:
            evidence = await asyncio.to_thread(self.private_evaluation, group_id, proposal_id)
            extras["private_evidence"] = await evidence if inspect.isawaitable(evidence) else evidence
        if self.commitments:
            extras["calendar_sync"] = self.commitments.status(group_id)
        return extras

    def add_routes(self, app: FastAPI, owner, progress):
        """`owner` checks the session and its CSRF token; `progress` holds each chat turn's current step."""
        writes, chat, ledger, membership, commitments = (self.writes, self.chat, self.ledger, self.membership,
                                                         self.commitments)
        chat.progress = progress
        zone = ZoneInfo(self.profile["timezone"])

        @app.post("/api/questions/{question_id}/answer")
        async def answer_owner_question(question_id: str, body: Message, request: Request):
            owner(request)
            try:
                return await self.answer_question(question_id, body.message.strip())
            except (ToolInputError, ValueError) as exc:
                raise HTTPException(409, str(exc))

        @app.put("/api/groups/{group_id}/sharing")
        async def group_sharing(group_id: str, body: Operations, request: Request):
            owner(request)
            try:
                await membership.share(group_id, sorted(set(body.operations) | {"verdict"}))
            except KeyError:
                raise HTTPException(404, "You're not in this group")
            return {"operations": body.operations}

        @app.get("/api/calendar")
        async def calendar(start: str, end: str, request: Request):
            owner(request)
            start_at, end_at = api_time(start, zone), api_time(end, zone)
            if not start_at < end_at or (end_at - start_at).days > MAX_CALENDAR_DAYS:
                raise HTTPException(422, "start before end, at most 62 days")
            events = await asyncio.to_thread(writes.calendar.events, start_at, end_at, zone)
            if commitments:
                overlays = commitments.events_between(start_at, end_at)
                linked = {e["group_id"] for e in overlays}
                events = [e for e in events if e.get("group_id") not in linked] + overlays
            return {"events": events}

        async def notices_for(result: dict, wait: bool) -> list[str]:
            """The notices of a change. Notes and rules show none, so their saves don't wait for the group check."""
            if wait:
                return await writes.after([result])
            writes.after_soon([result])
            return []

        async def outcome(result: dict, wait: bool = True) -> JSONResponse:
            notices = await notices_for(result, wait)
            if result.get("stale"):
                return JSONResponse({"change": result}, status_code=412)
            return JSONResponse({"change": result, "notices": notices}, status_code=200 if result["saved"] else 409)

        @app.post("/api/calendar")
        async def create_event(body: EventBody, request: Request):
            owner(request)
            if not (body.id and body.summary and body.start and body.end):
                raise HTTPException(422, "id, summary, start, and end are required")
            start, end = api_time(body.start, zone), api_time(body.end, zone)
            if not start < end:
                raise HTTPException(422, "The event has to end after it starts")
            return await outcome(await asyncio.to_thread(writes.create_event, f"{body.id}@representative", body.summary,
                                                         start, end, bool(body.tentative), body.repeat_or_none()))

        @app.patch("/api/calendar/{uid}")
        async def update_event(uid: str, body: EventBody, request: Request):
            owner(request)
            changes = {k: v for k, v in (("summary", body.summary), ("tentative", body.tentative)) if v is not None}
            changes |= {k: api_time(v, zone) for k, v in (("start", body.start), ("end", body.end)) if v}
            if "repeat" in body.model_fields_set:
                changes["repeat"] = body.repeat_or_none()
            if not changes:
                raise HTTPException(422, "nothing to change")
            if not body.etag:
                raise HTTPException(422, "read the event before changing it")
            return await outcome(await asyncio.to_thread(writes.update_event, uid, changes, body.etag))

        @app.delete("/api/calendar/{uid}")
        async def delete_event(uid: str, request: Request, etag: str | None = None):
            owner(request)
            if not etag:
                raise HTTPException(422, "read the event before deleting it")
            return await outcome(await asyncio.to_thread(writes.delete_event, uid, etag))

        @app.get("/api/notes")
        async def notes(request: Request):
            owner(request)
            return {"notes": sorted(await asyncio.to_thread(writes.notes.list), key=lambda n: n["modified"], reverse=True)}

        @app.get("/api/notes/{note_id}")
        async def note(note_id: int, request: Request):
            owner(request)
            try:
                return await asyncio.to_thread(writes.notes.get, note_id)
            except MissingRecord:
                raise HTTPException(404, "no such note") from None
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (403, 404):
                    raise HTTPException(404, "no such note") from None
                raise HTTPException(502, "notes are unavailable") from None
            except httpx.RequestError:
                raise HTTPException(502, "notes are unavailable") from None

        @app.post("/api/notes")
        async def create_note(body: NoteBody, request: Request):
            owner(request)
            if not body.title:
                raise HTTPException(422, "title is required")
            if not body.operation_id:
                raise HTTPException(422, "a change identifier is required")
            return await outcome(await asyncio.to_thread(writes.create_note, body.title, body.content, body.operation_id),
                                 wait=False)

        @app.put("/api/notes/{note_id}")
        async def update_note(note_id: int, body: NoteBody, request: Request):
            owner(request)
            if not body.etag:
                raise HTTPException(422, "read the note before changing it")
            return await outcome(await asyncio.to_thread(writes.update_note, note_id, body.content, body.etag),
                                 wait=False)

        @app.delete("/api/notes/{note_id}")
        async def delete_note(note_id: int, request: Request, etag: str | None = None):
            owner(request)
            if not etag:
                raise HTTPException(422, "read the note before deleting it")
            return await outcome(await asyncio.to_thread(writes.delete_note, note_id, etag), wait=False)

        @app.get("/api/rules")
        async def rules(request: Request):
            owner(request)
            return {**preferences.load(writes.preferences_path), "sharing": membership.defaults()}

        async def rule_outcome(result: dict) -> JSONResponse:
            if result.get("pending"):
                result["thread_id"] = await writes.ask(result)
            result = {k: v for k, v in result.items() if k != "confirm"}
            return JSONResponse({"change": result, "notices": await notices_for(result, wait=False)},
                                status_code=200 if result["saved"] or result.get("pending") else 409)

        @app.post("/api/rules")
        async def set_rule(body: RuleBody, request: Request):
            owner(request)
            rule = {**body.rule, "source": "explicit"}
            rule.setdefault("id", f"rule-{uuid.uuid4().hex[:8]}")
            errors = validation_errors("persona-preferences.schema.json", [rule])
            if errors:
                raise HTTPException(422, {"errors": errors})
            return await rule_outcome(writes.set_rule(rule, body.revision))

        @app.delete("/api/rules/{rule_id}")
        async def remove_rule(rule_id: str, revision: int, request: Request):
            owner(request)
            return await rule_outcome(writes.remove_rule(rule_id, revision))

        @app.put("/api/sharing")
        async def sharing(body: Sharing, request: Request):
            owner(request)
            membership.save_defaults(body.model_dump())
            return membership.defaults()

        @app.post("/api/confirm/{thread}")
        async def confirm(thread: str, body: Choice, request: Request):
            owner(request)
            entry = await chat.resolve(thread, body.choice)
            if entry is None:
                raise HTTPException(409, "There's nothing to confirm")
            return entry

        @app.get("/api/chat")
        async def transcript(request: Request):
            owner(request)
            return {"entries": chat.transcript()}

        @app.post("/api/chat")
        async def send(body: Message, request: Request):
            owner(request)
            if not body.operation_id:
                raise HTTPException(422, "a message identifier is required")
            try:
                return await chat.reply(body.message, body.operation_id, web_search=body.web_search)
            except ValueError as exc:
                raise HTTPException(409, str(exc))
            except (ToolInputError, httpx.HTTPError) as exc:
                raise HTTPException(503, "Current plans are unavailable. Try again.") from exc

        @app.post("/api/chat/start")
        async def chat_start(body: Start, request: Request):
            owner(request)
            if body.starter != "check":
                raise HTTPException(422, "Choose a valid chat start.")
            try:
                return await chat.reply(STARTERS["check"], body.operation_id, read_only=True)
            except ValueError as exc:
                raise HTTPException(409, str(exc))
            except (ToolInputError, httpx.HTTPError) as exc:
                raise HTTPException(503, "Current plans are unavailable. Try again.") from exc

        @app.post("/api/lockouts/{group_id}/reset")
        async def reset_lockout(group_id: str, request: Request):
            owner(request)
            ledger.reset_lockout(group_id)
            return {"reset": group_id}

        @app.get("/api/refused")
        async def refused(request: Request):
            owner(request)
            return {"refused": ledger.refused()[:50]}

        if self.setup:
            add_setup_routes(app, owner, self.setup, self.coordinator)
