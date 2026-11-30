"""The owner's app: a JSON API plus the React app in web/dist, served by each representative copy on
localhost only, under its own hostname (for example alice.localhost).

A request under any other host is redirected to that hostname, so the browser keeps each owner's
host-only session cookie to that owner's app. The owner signs in with the password issued at seeding;
the session is signed with this copy's own secret and every change needs the CSRF token from /api/me.
Calendar, notes, rules, chat, and the New group chat stay on this copy. Group operations go to the
coordinator with the owner's credential, which the coordination worker never holds. Owner decisions run
through the durable approval graph (agent/approval.py).
"""

import asyncio
import hashlib
import hmac
import inspect
import time
import uuid
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from langgraph.types import Command
from pydantic import BaseModel, Field

from representative.agent.approval import DECISIONS, build_approval_graph, thread_id
from representative.agent.intake import Intake, STARTERS
from representative.agent.loop import ToolInputError
from representative.agent.membership import Membership
from representative.agent.owner_chat import OwnerChat, owner_time
from representative.agent.owner_writes import OwnerWrites
from representative.disclosure.probing import RequestLedger
from representative.disclosure.gate import load_grants
from representative.tools import preferences
from representative.tools.nextcloud import MissingRecord
from representative.agent.private_evidence import NOTE_CHOICES, NOTE_CONFLICT
from representative.schemas import validation_errors
from schemas.runtime import source_identity

SESSION_SECONDS = 8 * 3600
WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"
MAX_CALENDAR_DAYS = 62
SIGN_IN_LIMIT = 10
SIGN_IN_WINDOW = 60
# The coordinator's server (uvicorn) closes a connection idle for 5 s, which is also the poll interval. The
# client drops its idle connections well before that, so no request goes out on a closing connection.
IDLE_CONNECTION_SECONDS = 2.0


def api_time(value: str, zone: ZoneInfo):
    try:
        return owner_time(value, zone, trust_offset=True)
    except ToolInputError:
        raise HTTPException(422, "Use a valid date and time")


class CoordinatorOwnerAPI:
    """The coordinator's owner API, called with this owner's bearer credential."""

    def __init__(self, base_url: str, owner_token: str):
        self._http = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=15.0,
                                       limits=httpx.Limits(max_connections=100, max_keepalive_connections=20,
                                                           keepalive_expiry=IDLE_CONNECTION_SECONDS),
                                       headers={"Authorization": f"Bearer {owner_token}"})

    async def _json(self, method: str, path: str, body: dict | None = None) -> dict:
        response = await self._http.request(method, path, json=body,
                                            timeout=300.0 if path.endswith("/messages") else 15.0)
        if response.status_code >= 500:
            response.raise_for_status()
        if response.status_code >= 400:
            raise HTTPException(response.status_code, response.json().get("detail", ""))
        return response.json()

    async def home(self) -> dict:
        return await self._json("GET", "/api/owner/home")

    async def users(self) -> dict:
        return await self._json("GET", "/api/users")

    async def group(self, group_id: str) -> dict:
        return await self._json("GET", f"/api/groups/{group_id}")

    async def create(self, request: dict) -> dict:
        return await self._json("POST", "/api/groups", request)

    async def join(self, group_id: str, operations: list[str]) -> dict:
        return await self._json("POST", f"/api/groups/{group_id}/join", {"operations": operations})

    async def action(self, group_id: str, name: str, body: dict | None = None) -> dict:
        return await self._json("POST", f"/api/groups/{group_id}/{name}", body or {})

    async def context_changed(self, message: dict) -> dict:
        """Retries network and server errors; returns permanent coordinator refusals to the owner."""
        try:
            return await self._json("POST", f"/api/groups/{message['group_id']}/context-changed", message)
        except HTTPException as exc:
            return {"detail": f"The coordinator refused the notice: {exc.detail}"}

    async def decide(self, request: dict, decision: str, operation_id: str, reason: str | None = None) -> dict:
        response = await self._http.post(f"/api/groups/{request['group_id']}/decisions", json={
            "proposal_id": request["proposal_id"], "proposal_version": request["proposal_version"],
            "terms_digest": request["terms_digest"], "evaluation_id": request["evaluation_id"],
            "decision": decision, "operation_id": operation_id, **({"reason": reason} if reason else {})})
        if response.status_code == 409:
            return {"status": "review_needed", "detail": response.json().get("detail", "")}
        response.raise_for_status()
        return {"status": "recorded", **response.json()}

    async def close(self):
        await self._http.aclose()


class Password(BaseModel):
    password: str = Field(max_length=256)


class Message(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    draft_id: str | None = Field(default=None, max_length=32)
    operation_id: str | None = Field(default=None, pattern="^[A-Za-z0-9-]{8,64}$")
    request: dict | None = None
    date_only: list[str] = Field(default_factory=list, max_length=10)
    web_search: bool = False


class WebSearch(BaseModel):
    enabled: bool


class Start(BaseModel):
    starter: str = Field(pattern="^(plan|ideas|message|check)$")
    draft_id: str = Field(pattern="^[A-Za-z0-9]{8,32}$")
    operation_id: str = Field(pattern="^[A-Za-z0-9-]{8,64}$")


class Decision(BaseModel):
    proposal_id: str = Field(max_length=128)
    decision: str
    reason: str | None = Field(default=None, pattern="^(day|time|other)$")


class EventBody(BaseModel):
    id: str | None = Field(default=None, pattern="^[A-Za-z0-9-]{8,64}$")
    summary: str | None = Field(default=None, min_length=1, max_length=200)
    start: str | None = Field(default=None, max_length=64)
    end: str | None = Field(default=None, max_length=64)
    tentative: bool | None = None
    etag: str | None = Field(default=None, max_length=200)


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


def build_owner_app(profile: dict, page_url: str, credentials: dict, coordinator: CoordinatorOwnerAPI,
                    checkpointer, writes: OwnerWrites, chat: OwnerChat, intake: Intake, membership: Membership,
                    ledger: RequestLedger, web_dist: Path = WEB_DIST, commitments=None,
                    private_evaluation=None, worker=None) -> FastAPI:
    chat.coordinator = coordinator
    chat.private_evaluation = private_evaluation
    graph = build_approval_graph(coordinator.decide, checkpointer)
    secret = credentials["session_secret"].encode()
    cookie = f"owner_session_{profile['id']}"
    page_host = urlsplit(page_url).netloc
    zone = ZoneInfo(profile["timezone"])
    app = FastAPI(title=f"{profile['name']}", docs_url=None, redoc_url=None, openapi_url=None)
    runtime = source_identity()
    sign_ins = deque()

    def questions(group_id=None):
        if not worker or not worker.evidence:
            return []
        grants = load_grants(membership.grants_path)
        return [q for q in worker.evidence.questions(group_id) if not grants.get(q["group_id"], {}).get("revoked")]

    def public_question(q):
        return {k: q.get(k) for k in ("id", "kind", "group_id", "proposal_id", "field", "question")}

    async def answer_question(question_id: str, text: str):
        if not text.strip():
            raise ToolInputError("An answer is required")
        question = next((q for q in questions() if q["id"] == question_id), None)
        if not question:
            raise ToolInputError("This question is unavailable or already answered")
        view = await coordinator.group(question["group_id"])
        group = view["group"]
        proposal = next((p for p in view["proposals"] if p["id"] == group["current_proposal_id"]), None)
        choosing = question.get("kind") == NOTE_CONFLICT
        if choosing and text.strip() not in NOTE_CHOICES:
            raise ToolInputError("Choose \u201cIt's fine this time\u201d or \u201cKeep my preference\u201d on the group page")
        fingerprint = None if choosing else await asyncio.to_thread(
            worker.inputs_fingerprint, question["request"], include_answers=False)
        grant = load_grants(membership.grants_path).get(question["group_id"])
        if (not grant or grant.get("revoked") or not proposal or group["state"] in ("Agreed", "Closed")
                or proposal["id"] != question["proposal_id"]
                or proposal["terms"] != question["request"]["terms"]
                or fingerprint != question["fingerprint"]):
            raise ToolInputError("The plan or your information changed; review the current question")
        worker.evidence.answer(question_id, text)
        notices = await writes.notifier.context_changed()
        return {"saved": True, "kind": "question", "action": "answered", "title": question["question"],
                "group_id": question["group_id"], "notices": notices, "evaluation_input": False,
                "record": {"id": question_id, "group_id": question["group_id"]}}

    chat.owner_questions = lambda: [public_question(q) for q in questions()]
    chat.answer_question = answer_question

    def active_group(group_id):
        if load_grants(membership.grants_path).get(group_id, {}).get("withdrawn"):
            raise HTTPException(409, "You have left this group")

    @app.middleware("http")
    async def own_hostname(request: Request, call_next):
        if request.headers.get("host") != page_host:
            query = f"?{request.url.query}" if request.url.query else ""
            return RedirectResponse(f"{page_url.rstrip('/')}{request.url.path}{query}", status_code=307)
        return await call_next(request)

    @app.exception_handler(httpx.HTTPError)
    async def coordinator_down(request: Request, exc: httpx.HTTPError):
        return JSONResponse({"detail": "offline"}, status_code=503)

    def sign(value: str) -> str:
        return hmac.new(secret, value.encode(), hashlib.sha256).hexdigest()

    def session_of(request: Request) -> str | None:
        raw = request.cookies.get(cookie, "")
        value, _, signature = raw.rpartition(".")
        if not value or not hmac.compare_digest(signature, sign(value)):
            return None
        return value if float(value.split(":")[1]) > time.time() else None

    def owner(request: Request) -> str:
        """The signed-in session; a change also needs this session's CSRF token in X-CSRF-Token."""
        session = session_of(request)
        if not session:
            raise HTTPException(401, "sign in")
        if request.method != "GET" and not hmac.compare_digest(request.headers.get("x-csrf-token", ""),
                                                               sign("csrf:" + session)):
            raise HTTPException(403, "missing or wrong CSRF token")
        return session

    @app.post("/api/session")
    async def sign_in(body: Password):
        at = time.monotonic()
        while sign_ins and sign_ins[0] <= at - SIGN_IN_WINDOW:
            sign_ins.popleft()
        if len(sign_ins) >= SIGN_IN_LIMIT:
            raise HTTPException(429, "Too many sign-in attempts. Try again in a minute.",
                                headers={"Retry-After": str(SIGN_IN_WINDOW)})
        sign_ins.append(at)
        if not hmac.compare_digest(body.password.encode(), credentials["owner_password"].encode()):
            raise HTTPException(401, "wrong password")
        value = f"{profile['id']}:{time.time() + SESSION_SECONDS:.0f}"
        response = JSONResponse({"signed_in": True})
        response.set_cookie(cookie, f"{value}.{sign(value)}", httponly=True, samesite="strict", max_age=SESSION_SECONDS)
        return response

    @app.delete("/api/session")
    async def sign_out(request: Request):
        owner(request)
        response = JSONResponse({"signed_in": False})
        response.delete_cookie(cookie)
        return response

    @app.get("/api/hello")
    async def hello():
        """The owner's first name for the sign-in screen; the hostname already names this owner."""
        return {"name": profile["name"], "runtime": runtime}

    @app.get("/api/me")
    async def me(request: Request):
        session = owner(request)
        return {"id": profile["id"], "name": profile["name"], "timezone": profile["timezone"],
                "csrf": sign("csrf:" + session), "simulated": True}

    @app.get("/api/domains")
    async def domains(request: Request):
        owner(request)
        return {"domains": list(writes.domains.values())}

    @app.get("/api/users")
    async def users(request: Request):
        owner(request)
        return await coordinator.users()

    async def approvals(home: dict) -> list[dict]:
        """Each pending decision gets a durable approval thread; returns the threads that wait for the owner,
        including decisions not sent yet."""
        current = set()
        for item in home["pending"]:
            if load_grants(membership.grants_path).get(item["group_id"], {}).get("withdrawn"):
                continue
            if any(q["proposal_id"] == item["proposal_id"] for q in questions(item["group_id"])):
                continue
            config = {"configurable": {"thread_id": thread_id(item)}}
            current.add(thread_id(item))
            if not (await graph.aget_state(config)).values:
                await graph.ainvoke({"request": item}, config)
        waiting = []
        seen = set()
        async for checkpoint in checkpointer.alist(None):
            seen.add(checkpoint.config["configurable"]["thread_id"])
        for tid in seen:
            state = await graph.aget_state({"configurable": {"thread_id": tid}})
            if (state.next == ("ask",) and tid in current) or state.next == ("submit",):
                waiting.append({**state.values["request"], "thread_id": tid,
                                "unsent": state.next == ("submit",)})
        return waiting

    @app.get("/api/home")
    async def home(request: Request):
        owner(request)
        try:
            data = await coordinator.home()
        except httpx.HTTPError:
            data = None
        if data:
            await membership.sync(data)
            data["approvals"] = await approvals(data)
            grants = load_grants(membership.grants_path)
            for group in data["groups"]:
                group["left"] = group.get("left") or grants.get(group["id"], {}).get("withdrawn", False)
            data["pending"] = [item for item in data["pending"] if not grants.get(item["group_id"], {}).get("withdrawn")]
        titles = {g["id"]: g["title"] for g in (data or {}).get("groups", [])}
        return {**(data or {"groups": [], "pending": [], "reopen": [], "approvals": []}), "offline": data is None,
                "starters": [{"id": key, "question": question} for key, question in STARTERS.items()],
                "questions": [public_question(q) for q in questions() if any(
                    g["id"] == q["group_id"] and g["current_proposal_id"] == q["proposal_id"]
                    for g in (data or {}).get("groups", []))],
                "calendar_sync": commitments.status() if commitments else {},
                "confirmations": await writes.pending_confirmations(),
                "lockouts": [{"group_id": g, "title": titles.get(g, g)} for g in ledger.locked_groups()]}

    @app.post("/api/groups")
    async def create_group(request: Request):
        owner(request)
        body = await request.json()
        return await coordinator.create({**body, "timezone": profile["timezone"]})

    @app.get("/api/groups/{group_id}")
    async def group(group_id: str, request: Request):
        owner(request)
        view = await coordinator.group(group_id)
        grant = load_grants(membership.grants_path).get(group_id, {})
        if grant.get("withdrawn"):
            next(m for m in view["group"]["members"] if m["owner_id"] == profile["id"])["withdrawn"] = True
            view["withdrawal_pending"] = bool(grant.get("pending_withdraw"))
        pid = view["group"]["current_proposal_id"]
        state = await graph.aget_state({"configurable": {"thread_id": f"{group_id}:{pid}"}}) if pid else None
        view["my_decision"] = None
        view["owner_questions"] = [public_question(q) for q in questions(group_id) if q["proposal_id"] == pid]
        if private_evaluation:
            evidence = await asyncio.to_thread(private_evaluation, group_id, pid)
            view["private_evidence"] = await evidence if inspect.isawaitable(evidence) else evidence
        if commitments:
            view["calendar_sync"] = commitments.status(group_id)
        if state and state.values:
            view["my_decision"] = {"waiting": state.next == ("ask",), "unsent": state.next == ("submit",),
                                   "decision": state.values.get("decision"),
                                   "outcome": state.values.get("outcome"), "request": state.values["request"]}
        return view

    @app.post("/api/groups/{group_id}/messages")
    async def message_group(group_id: str, body: Message, request: Request):
        owner(request)
        active_group(group_id)
        return await coordinator.action(group_id, "messages", {"message": body.message,
            "operation_id": body.operation_id, "timezone": profile["timezone"]})

    @app.post("/api/groups/{group_id}/request-drafts/{draft_id}/apply")
    async def apply_group_request(group_id: str, draft_id: str, request: Request):
        owner(request)
        active_group(group_id)
        return await coordinator.action(group_id, f"request-drafts/{draft_id}/apply")

    async def correction_view(group_id: str) -> dict:
        active_group(group_id)
        view = await coordinator.group(group_id)
        group = view["group"]
        if not any(m["owner_id"] == profile["id"] and m["role"] == "organizer" for m in group["members"]):
            raise HTTPException(403, "only the organizer can edit the request")
        if group["state"] in ("Agreed", "Closed"):
            raise HTTPException(409, "the agreed request cannot be edited")
        return view

    @app.get("/api/groups/{group_id}/intake")
    async def correction_draft(group_id: str, request: Request):
        owner(request)
        return intake.seed_group(await correction_view(group_id))

    @app.post("/api/groups/{group_id}/intake")
    async def correction_turn(group_id: str, body: Message, request: Request):
        owner(request)
        view = await correction_view(group_id)
        seed = intake.seed_group(view)
        if body.draft_id and body.draft_id != seed["draft_id"]:
            raise HTTPException(409, "the request changed; review the latest request")
        result = await intake.reply(seed["draft_id"], body.message, (await coordinator.users())["users"],
            request=body.request, date_only=body.date_only, operation_id=body.operation_id,
            web_search=body.web_search)
        if result.get("retryable"):
            raise HTTPException(503, result["reply"])
        return {**result, "request_revision": seed["request_revision"], "research_revision": seed["research_revision"]}

    @app.post("/api/groups/{group_id}/decide")
    async def decide(group_id: str, body: Decision, request: Request):
        owner(request)
        active_group(group_id)
        if body.decision not in DECISIONS:
            raise HTTPException(422, "approve or reject")
        if body.decision == "approve" and any(q["proposal_id"] == body.proposal_id for q in questions(group_id)):
            raise HTTPException(409, "answer the current question before reviewing approval")
        config = {"configurable": {"thread_id": f"{group_id}:{body.proposal_id}"}}
        state = await graph.aget_state(config)
        if state.next == ("ask",):
            reason = body.reason if body.decision == "reject" else None
            await graph.ainvoke(Command(resume={"decision": body.decision, "reason": reason}), config)
        elif state.next == ("submit",):
            await graph.ainvoke(None, config)
        else:
            raise HTTPException(409, "nothing waits for your decision on this version")
        return {"outcome": (await graph.aget_state(config)).values.get("outcome")}

    @app.post("/api/questions/{question_id}/answer")
    async def answer_owner_question(question_id: str, body: Message, request: Request):
        owner(request)
        try:
            return await answer_question(question_id, body.message.strip())
        except (ToolInputError, ValueError) as exc:
            raise HTTPException(409, str(exc))

    @app.post("/api/groups/{group_id}/web-search")
    async def group_web_search(group_id: str, body: WebSearch, request: Request):
        owner(request)
        active_group(group_id)
        return await coordinator.action(group_id, "web-search", {"enabled": body.enabled})

    @app.post("/api/groups/{group_id}/{action}")
    async def group_action(group_id: str, action: str, request: Request):
        owner(request)
        if action == "withdraw":
            try:
                return await membership.withdraw(group_id)
            except KeyError:
                raise HTTPException(404, "not a member")
        active_group(group_id)
        if action not in ("reopen", "resume", "retry", "close"):
            raise HTTPException(404)
        body = await request.json() if action in ("reopen", "retry") else {}
        if action == "retry":
            if "request" in body:
                body = {**body, "request": {**body["request"], "timezone": profile["timezone"]}}
            else:
                body = {**body, "timezone": profile["timezone"]}
        return await coordinator.action(group_id, action, body)

    @app.put("/api/groups/{group_id}/sharing")
    async def group_sharing(group_id: str, body: Operations, request: Request):
        owner(request)
        try:
            await membership.share(group_id, sorted(set(body.operations) | {"verdict"}))
        except KeyError:
            raise HTTPException(404, "not a member")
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

    async def outcome(result: dict) -> JSONResponse:
        notices = await writes.after([result])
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
            raise HTTPException(422, "the event must end after it starts")
        return await outcome(await asyncio.to_thread(writes.create_event, f"{body.id}@representative", body.summary, start, end,
                                                     bool(body.tentative)))

    @app.patch("/api/calendar/{uid}")
    async def update_event(uid: str, body: EventBody, request: Request):
        owner(request)
        changes = {k: v for k, v in (("summary", body.summary), ("tentative", body.tentative)) if v is not None}
        changes |= {k: api_time(v, zone) for k, v in (("start", body.start), ("end", body.end)) if v}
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
        return await outcome(await asyncio.to_thread(writes.create_note, body.title, body.content, body.operation_id))

    @app.put("/api/notes/{note_id}")
    async def update_note(note_id: int, body: NoteBody, request: Request):
        owner(request)
        if not body.etag:
            raise HTTPException(422, "read the note before changing it")
        return await outcome(await asyncio.to_thread(writes.update_note, note_id, body.content, body.etag))

    @app.delete("/api/notes/{note_id}")
    async def delete_note(note_id: int, request: Request, etag: str | None = None):
        owner(request)
        if not etag:
            raise HTTPException(422, "read the note before deleting it")
        return await outcome(await asyncio.to_thread(writes.delete_note, note_id, etag))

    @app.get("/api/rules")
    async def rules(request: Request):
        owner(request)
        return {**preferences.load(writes.preferences_path), "sharing": membership.defaults()}

    async def rule_outcome(result: dict) -> JSONResponse:
        if result.get("pending"):
            result["thread_id"] = await writes.ask(result)
        result = {k: v for k, v in result.items() if k != "confirm"}
        return JSONResponse({"change": result, "notices": await writes.after([result])},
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
            raise HTTPException(409, "nothing waits for this confirmation")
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

    @app.post("/api/intake/start")
    async def intake_start(body: Start, request: Request):
        owner(request)
        try:
            return await intake.start(body.draft_id, body.starter)
        except ToolInputError as exc:
            raise HTTPException(422, str(exc))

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

    @app.post("/api/intake")
    async def intake_turn(body: Message, request: Request):
        owner(request)
        try:
            result = await intake.reply(body.draft_id, body.message, (await coordinator.users())["users"],
                request=body.request, date_only=body.date_only, operation_id=body.operation_id,
                web_search=body.web_search)
            if result.get("retryable"):
                raise HTTPException(503, result["reply"])
            return result
        except ToolInputError as exc:
            raise HTTPException(422, str(exc))

    @app.post("/api/lockouts/{group_id}/reset")
    async def reset_lockout(group_id: str, request: Request):
        owner(request)
        ledger.reset_lockout(group_id)
        return {"reset": group_id}

    @app.get("/api/refused")
    async def refused(request: Request):
        owner(request)
        return {"refused": ledger.refused()[:50]}

    if (web_dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=web_dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def web_app(path: str):
            if path.startswith("api/"):
                raise HTTPException(404)
            file = (web_dist / path).resolve()
            if path and file.is_file() and web_dist.resolve() in file.parents:
                return FileResponse(file)
            return FileResponse(web_dist / "index.html")

    return app
