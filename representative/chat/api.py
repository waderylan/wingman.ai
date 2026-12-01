"""One owner's app: a JSON API behind the service's host app (chat/host.py), which signs people in and passes
each /api request to the app of the owner its session names.

This app checks again that the session belongs to its owner, and every change needs the session's CSRF
token from /api/me. Calendar, notes, rules, chat, and the New group chat stay on this owner's records. Group
operations go to the coordinator with the owner's credential, which the coordination worker never holds.
Owner decisions run through the durable approval graph (agent/approval.py).
"""

import asyncio
import inspect
import uuid
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, HTTPException, Path as PathParam, Query, Request
from fastapi.responses import JSONResponse
from langgraph.types import Command
from pydantic import BaseModel, Field

from representative.agent.approval import DECISIONS, build_approval_graph, thread_id
from representative.agent.intake import Intake, STARTERS
from representative.agent.loop import ToolInputError
from representative.agent.membership import Membership
from representative.agent.owner_chat import OwnerChat, owner_time
from representative.agent.owner_writes import OwnerWrites
from representative.agent.progress import Progress
from representative.disclosure.probing import RequestLedger
from representative.disclosure.gate import load_grants
from representative.tools import preferences
from representative.tools.calendar import repeat_rule
from representative.tools.nextcloud import MissingRecord
from representative.agent.private_evidence import NOTE_CHOICES, NOTE_CONFLICT
from representative.chat.inspector import Inspector
from representative.chat.setup_routes import add_setup_routes
from representative.schemas import validation_errors

MAX_CALENDAR_DAYS = 62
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

    async def friends(self) -> dict:
        return await self._json("GET", "/api/friends")

    async def request_friend(self, username: str) -> dict:
        return await self._json("POST", "/api/friends/requests", {"username": username})

    async def accept_friend(self, username: str) -> dict:
        return await self._json("POST", f"/api/friends/{quote(username, safe='')}/accept")

    async def remove_friend(self, username: str) -> dict:
        return await self._json("DELETE", f"/api/friends/{quote(username, safe='')}")

    async def group(self, group_id: str) -> dict:
        return await self._json("GET", f"/api/groups/{group_id}")

    async def model_calls(self, group_id: str) -> list[dict] | None:
        """The coordinator's model calls for a group, or None when its inspector is off."""
        try:
            return (await self._json("GET", f"/api/groups/{group_id}/model-calls"))["calls"]
        except HTTPException as exc:
            if exc.status_code == 404:
                return None
            raise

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


class Message(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    draft_id: str | None = Field(default=None, max_length=32)
    operation_id: str | None = Field(default=None, pattern="^[A-Za-z0-9-]{8,64}$")
    request: dict | None = None
    date_only: list[str] = Field(default_factory=list, max_length=10)
    web_search: bool = False


class WebSearch(BaseModel):
    enabled: bool


class FriendRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)


class Start(BaseModel):
    starter: str = Field(pattern="^(plan|ideas|message|check)$")
    draft_id: str = Field(pattern="^[A-Za-z0-9]{8,32}$")
    operation_id: str = Field(pattern="^[A-Za-z0-9-]{8,64}$")


class Decision(BaseModel):
    proposal_id: str = Field(max_length=128)
    decision: str
    reason: str | None = Field(default=None, pattern="^(day|time|other)$")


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


def build_owner_app(profile: dict, sessions, coordinator: CoordinatorOwnerAPI,
                    checkpointer, writes: OwnerWrites, chat: OwnerChat, intake: Intake, membership: Membership,
                    ledger: RequestLedger, commitments=None,
                    private_evaluation=None, worker=None, setup=None, inspector: Inspector | None = None) -> FastAPI:
    """`inspector` is set only when the service config turns the under-the-hood inspector on."""
    chat.coordinator = coordinator
    progress = Progress()
    chat.progress = progress
    if intake:
        intake.progress = progress
    chat.private_evaluation = private_evaluation
    graph = build_approval_graph(coordinator.decide, checkpointer)
    zone = ZoneInfo(profile["timezone"])
    app = FastAPI(title=f"{profile['name']}", docs_url=None, redoc_url=None, openapi_url=None)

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
            raise HTTPException(409, "You left this group")

    @app.exception_handler(httpx.HTTPError)
    async def coordinator_down(request: Request, exc: httpx.HTTPError):
        return JSONResponse({"detail": "offline"}, status_code=503)

    def owner(request: Request) -> str:
        """The signed-in session of this owner; a change also needs this session's CSRF token in X-CSRF-Token."""
        session = sessions.read(request)
        if not session or sessions.owner_id(session) != profile["id"]:
            raise HTTPException(401, "sign in")
        if request.method != "GET" and not sessions.csrf_matches(session, request.headers.get("x-csrf-token", "")):
            raise HTTPException(403, "missing or wrong CSRF token")
        return session

    @app.get("/api/me")
    async def me(request: Request):
        session = owner(request)
        return {"id": profile["id"], "name": profile["name"], "timezone": profile["timezone"],
                "csrf": sessions.csrf(session), "simulated": profile["simulated"], "inspect": inspector is not None}

    @app.get("/api/progress/{operation_id}")
    async def turn_progress(operation_id: str, request: Request):
        """The current step of this owner's chat or setup turn, while it runs."""
        owner(request)
        return progress.get(operation_id)

    @app.get("/api/domains")
    async def domains(request: Request):
        owner(request)
        return {"domains": list(writes.domains.values())}

    @app.get("/api/users")
    async def users(request: Request):
        owner(request)
        return await coordinator.users()

    @app.get("/api/friends")
    async def friends(request: Request):
        owner(request)
        return await coordinator.friends()

    @app.post("/api/friends/requests")
    async def request_friend(body: FriendRequest, request: Request):
        owner(request)
        return await coordinator.request_friend(body.username.strip().lower())

    @app.post("/api/friends/{username}/accept")
    async def accept_friend(username: str, request: Request):
        owner(request)
        return await coordinator.accept_friend(username)

    @app.delete("/api/friends/{username}")
    async def remove_friend(username: str, request: Request):
        owner(request)
        return await coordinator.remove_friend(username)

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
            data["friend_requests"] = (await coordinator.friends())["incoming"]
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
        return {**(data or {"groups": [], "pending": [], "reopen": [], "approvals": [],
                                      "friend_requests": []}), "offline": data is None,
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
            raise HTTPException(403, "Only the organizer can edit the request")
        if group["state"] in ("Agreed", "Closed"):
            raise HTTPException(409, "This plan is already agreed, so the request can't change")
        return view

    def other_members(view: dict) -> list[dict]:
        return [{"id": m["owner_id"], "name": m["name"]} for m in view["group"]["members"]
                if m["owner_id"] != profile["id"]]

    @app.get("/api/groups/{group_id}/intake")
    async def correction_draft(group_id: str, request: Request):
        owner(request)
        view = await correction_view(group_id)
        return {**intake.seed_group(view), "people": other_members(view)}

    @app.post("/api/groups/{group_id}/intake")
    async def correction_turn(group_id: str, body: Message, request: Request):
        owner(request)
        view = await correction_view(group_id)
        seed = intake.seed_group(view)
        if body.draft_id and body.draft_id != seed["draft_id"]:
            raise HTTPException(409, "The request changed. Review the latest version.")
        # Membership is fixed, so people who are no longer friends stay valid and named in this group's edit.
        friends = (await coordinator.users())["users"]
        known = {u["id"] for u in friends}
        users = [*friends, *(p for p in other_members(view) if p["id"] not in known)]
        result = await intake.reply(seed["draft_id"], body.message, users,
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
            raise HTTPException(409, "Answer the question first, then approve.")
        config = {"configurable": {"thread_id": f"{group_id}:{body.proposal_id}"}}
        state = await graph.aget_state(config)
        if state.next == ("ask",):
            reason = body.reason if body.decision == "reject" else None
            await graph.ainvoke(Command(resume={"decision": body.decision, "reason": reason}), config)
        elif state.next == ("submit",):
            await graph.ainvoke(None, config)
        else:
            raise HTTPException(409, "There's nothing to approve right now")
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
                raise HTTPException(404, "You're not in this group")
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
            raise HTTPException(422, "The event has to end after it starts")
        return await outcome(await asyncio.to_thread(writes.create_event, f"{body.id}@representative", body.summary, start, end,
                                                     bool(body.tentative), body.repeat_or_none()))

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

    def inspecting(request: Request):
        owner(request)
        if inspector is None:
            raise HTTPException(404)

    @app.get("/api/turns/{operation_id}/details")
    async def turn_details(request: Request, operation_id: str = PathParam(pattern="^[A-Za-z0-9-]{8,64}$"),
                           draft_id: str | None = Query(default=None, pattern="^[A-Za-z0-9]{1,64}$")):
        inspecting(request)
        return {"steps": await asyncio.to_thread(inspector.turn, operation_id, draft_id)}

    @app.get("/api/groups/{group_id}/details")
    async def group_details(group_id: str, request: Request):
        """The coordinator's calls for the group (members only) and this owner's own representative's calls."""
        inspecting(request)
        coordinator_calls = await coordinator.model_calls(group_id)
        return {"coordinator": coordinator_calls, "representative": await asyncio.to_thread(inspector.group, group_id)}

    if setup:
        add_setup_routes(app, owner, setup, coordinator)
    return app
