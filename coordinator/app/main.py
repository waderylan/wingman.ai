"""Coordinator API (JSON only): directory, groups and their requests, joining, owner decisions, context
changes and requests, and the outbox task handler. Every caller is an owner's agent presenting that
owner's bearer credential; people reach this API only through their own representative."""

import asyncio
import hashlib
import logging
import re
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Literal
from zoneinfo import available_timezones

from fastapi import FastAPI, HTTPException, Path, Request
from google.cloud.firestore import AsyncClient
from google.cloud.firestore_v1 import FieldFilter
from pydantic import BaseModel, Field

from a2a.types import TaskState

from coordinator.app.a2a_client import A2AParticipantClient, AgentUnavailable, answer_from
from coordinator.app import conversation, enrollment, friends
from coordinator.app.planning_view import public_planning, public_planning_events
from coordinator.app.auth import owner_from, verify_cloud_task, verify_enrollment
from coordinator.app.lifecycle import Conflict, Lifecycle, MembershipBusy, RateLimited, open_suggestion
from coordinator.app.model_client import CoordinatorModel
from coordinator.app.outbox import DRAFT_SECONDS, Dispatcher
from coordinator.app.proposals import domains, request_errors
from coordinator.app.schemas import validation_errors
from coordinator.app.settings import load_settings
from coordinator.app.tasks import CloudTasksQueue, LocalTaskQueue
from schemas.runtime import source_identity
from schemas.research import public_sources

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("a2a").setLevel(logging.WARNING)
settings = load_settings()
SWEEP_SECONDS = 30
IDLE_SECONDS = DRAFT_SECONDS + 60
GROUP_MESSAGE_SECONDS = 45


@asynccontextmanager
async def lifespan(app: FastAPI):
    db = AsyncClient(project=settings.project, database=settings.database)
    lifecycle = Lifecycle(db)
    model = CoordinatorModel.from_env(db)
    dispatcher = Dispatcher(db, lifecycle, A2AParticipantClient(), model)
    queue = LocalTaskQueue(dispatcher.run) if settings.task_queue == "local" else CloudTasksQueue(settings)
    dispatcher.enqueue = queue.enqueue
    dispatcher.keep_replies = settings.inspect
    app.state.db, app.state.lifecycle, app.state.dispatcher, app.state.a2a = db, lifecycle, dispatcher, dispatcher.a2a
    app.state.conversation_model = model
    app.state.runtime = source_identity()
    await dispatcher.sweep()
    sweeper = asyncio.create_task(sweep_idle(dispatcher)) if settings.task_queue == "local" else None
    yield
    if sweeper:
        sweeper.cancel()
    await queue.close()
    await model.close()


async def sweep_idle(dispatcher: Dispatcher):
    """Local mode: hands stranded outbox records back to the in-process queue, whose retries are bounded."""
    while True:
        await asyncio.sleep(SWEEP_SECONDS)
        try:
            await dispatcher.sweep(idle=timedelta(seconds=IDLE_SECONDS))
        except Exception:
            logging.getLogger(__name__).exception("periodic sweep failed")


app = FastAPI(title="Coordinator", lifespan=lifespan)


@app.get("/health")
async def health(request: Request):
    await request.app.state.db.collection("owners").limit(1).get()
    return {"status": "ready", "runtime": request.app.state.runtime, "project": settings.project}


OWNER_ID_PATTERN = "^[a-z][a-z0-9-]{1,31}$"


class EnrollmentBody(BaseModel):
    owner_id: str = Field(pattern=OWNER_ID_PATTERN)
    name: str = Field(min_length=1, max_length=128)
    simulated: bool
    owner_token_hash: str = Field(pattern="^[0-9a-f]{64}$")
    a2a_url: str = Field(max_length=512)
    coordinator_token: str = Field(min_length=16, max_length=256)


class AgentBody(BaseModel):
    a2a_url: str = Field(max_length=512)
    coordinator_token: str = Field(min_length=16, max_length=256)


class DecisionBody(BaseModel):
    proposal_id: str = Field(max_length=128)
    proposal_version: int = Field(ge=1)
    terms_digest: str = Field(pattern="^[0-9a-f]{64}$")
    evaluation_id: str = Field(max_length=128)
    decision: Literal["approve", "reject"]
    reason: Literal["day", "time", "other"] | None = None
    operation_id: str = Field(max_length=256)


class DispatchBody(BaseModel):
    op_id: str = Field(max_length=512)


class GroupMessageBody(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    operation_id: str | None = Field(default=None, pattern="^[A-Za-z0-9-]{8,64}$")
    timezone: str | None = Field(default=None, max_length=64)


class WebSearchBody(BaseModel):
    enabled: bool


class ReopenBody(BaseModel):
    reopen: bool


class JoinBody(BaseModel):
    operations: list[str] = Field(max_length=40)


class FriendRequestBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)


class ContextRequestBody(BaseModel):
    member: str = Field(max_length=128, description="owner id of the member whose representative is asked")
    item: Literal["availability", "limit"]
    field: str | None = Field(default=None, max_length=64)
    window_start: str | None = Field(default=None, max_length=64)
    window_end: str | None = Field(default=None, max_length=64)


def checked_request(body: dict) -> tuple[dict, dict]:
    """The request and its domain, or HTTP 422 with every error."""
    errors = validation_errors("group-request.schema.json", body)
    domain = domains().get(body.get("domain")) if not errors else None
    if not errors and domain is None:
        errors = [f"domain: no group type {body['domain']!r}"]
    errors = errors or request_errors(domain, body)
    if errors:
        raise HTTPException(422, {"errors": errors})
    return body, domain


async def member_view(db: AsyncClient, group_id: str, owner_id: str) -> dict:
    snap = await db.collection("groups").document(group_id).get()
    if not snap.exists or owner_id not in snap.get("member_owner_ids"):
        raise HTTPException(403, "You're not in this group")
    group = snap.to_dict()
    member = next(m for m in group["members"] if m["owner_id"] == owner_id)
    if member.get("removed"):
        return (await db.collection("groups").document(group_id).collection("departures").document(owner_id).get()).to_dict() or group
    return group


@app.post("/api/enrollments", status_code=201)
async def enroll_owner(body: EnrollmentBody, request: Request):
    """Creates the owner and agent records for a new owner id; 409 when the id is taken. Needs the enrollment credential."""
    verify_enrollment(request, settings)
    await enrollment.enroll(request.app.state.db, body.owner_id, body.name, body.simulated, body.owner_token_hash,
                            body.a2a_url, body.coordinator_token, settings.allow_local_agent_urls)
    return {"owner_id": body.owner_id}


@app.put("/api/enrollments/{owner_id}/agent")
async def replace_enrolled_agent(body: AgentBody, request: Request, owner_id: str = Path(pattern=OWNER_ID_PATTERN)):
    """Replaces an enrolled owner's A2A URL and coordinator token (reconnect, switch to hosted); 404 for an
    unknown owner. Needs the enrollment credential."""
    verify_enrollment(request, settings)
    await enrollment.replace_agent(request.app.state.db, owner_id, body.a2a_url, body.coordinator_token,
                                   settings.allow_local_agent_urls)
    return {"owner_id": owner_id}


@app.delete("/api/enrollments/{owner_id}")
async def remove_enrollment(request: Request, owner_id: str = Path(pattern=OWNER_ID_PATTERN)):
    """Removes an enrollment that never became an account; 409 when the owner is in a group. Needs the enrollment credential."""
    verify_enrollment(request, settings)
    await enrollment.remove(request.app.state.db, owner_id)
    return {"removed": owner_id}


@app.get("/api/users")
async def users(request: Request):
    """The caller's accepted friends (id and name), for the people picker."""
    db: AsyncClient = request.app.state.db
    owner = await owner_from(request, db)
    return {"users": (await friends.listing(db, owner["id"]))["friends"]}


@app.get("/api/friends")
async def friend_list(request: Request):
    """The caller's friends, friend requests received (incoming) and friend requests sent (outgoing)."""
    db: AsyncClient = request.app.state.db
    owner = await owner_from(request, db)
    return await friends.listing(db, owner["id"])


@app.post("/api/friends/requests")
async def friend_request(body: FriendRequestBody, request: Request):
    """Asks the user with this exact username to be friends; accepts at once if they already asked the caller."""
    db: AsyncClient = request.app.state.db
    owner = await owner_from(request, db)
    return await friends.request(db, owner["id"], body.username)


@app.post("/api/friends/{username}/accept")
async def friend_accept(username: str, request: Request):
    db: AsyncClient = request.app.state.db
    owner = await owner_from(request, db)
    return await friends.accept(db, owner["id"], username)


@app.delete("/api/friends/{username}")
async def friend_remove(username: str, request: Request):
    """Removes a friend, declines a request received, or cancels a request sent. Shared groups are unchanged."""
    db: AsyncClient = request.app.state.db
    owner = await owner_from(request, db)
    return await friends.remove(db, owner["id"], username)


@app.post("/api/groups")
async def create_group(request: Request):
    """Creates a group from a request; the caller is its organizer and every invitee must be a platform user
    and one of the organizer's friends."""
    db: AsyncClient = request.app.state.db
    owner = await owner_from(request, db)
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(422, {"errors": ["request: expected an object"]})
    operation_id = payload.pop("operation_id", None)
    if operation_id is not None and (not isinstance(operation_id, str) or not re.fullmatch(r"[A-Za-z0-9-]{8,64}", operation_id)):
        raise HTTPException(422, {"errors": ["operation_id: use 8 to 64 letters, numbers or hyphens"]})
    if operation_id:
        errors = validation_errors("group-request.schema.json", payload)
        if errors:
            raise HTTPException(422, {"errors": errors})
        try:
            receipt = await request.app.state.lifecycle.creation_receipt(owner["id"], operation_id, payload)
        except Conflict as exc:
            raise HTTPException(409, str(exc))
        if receipt:
            group_id, ops = receipt
            await request.app.state.dispatcher.enqueue_all(ops)
            return {"id": group_id}
    body, domain = checked_request(payload)
    people = []
    for owner_id in [owner["id"], *(i for i in body["invitees"] if i != owner["id"])]:
        snap = await db.collection("owners").document(owner_id).get()
        agents = await db.collection("agents").where(filter=FieldFilter("owner_id", "==", owner_id)).get()
        if not snap.exists or not agents:
            raise HTTPException(422, {"errors": [f"invitees: no user {owner_id!r}"]})
        people.append({"id": owner_id, "name": snap.get("name"), "agent_id": agents[0].id})
    if len(people) < 2:
        raise HTTPException(422, {"errors": ["invitees: invite at least one other person"]})
    friend_ids = {f["id"] for f in (await friends.listing(db, owner["id"]))["friends"]}
    if strangers := [p["name"] for p in people[1:] if p["id"] not in friend_ids]:
        raise HTTPException(422, {"errors": [f"invitees: {name} isn't your friend yet" for name in strangers]})
    try:
        group_id, ops = await request.app.state.lifecycle.create(people[0], body, domain, people[1:], operation_id=operation_id)
    except Conflict as exc:
        raise HTTPException(409, str(exc))
    await request.app.state.dispatcher.enqueue_all(ops)
    return {"id": group_id}


@app.get("/api/groups/{group_id}")
async def group_view(group_id: str, request: Request):
    """Shared group state for its members: request, proposals with permitted evaluation fields and decisions,
    deliveries, permitted context requests and answers, and activity. Private model context is excluded."""
    db: AsyncClient = request.app.state.db
    owner = await owner_from(request, db)
    group = await member_view(db, group_id, owner["id"])
    group_ref = db.collection("groups").document(group_id)
    left_at = next(m for m in group["members"] if m["owner_id"] == owner["id"]).get("withdrawn_at")
    names = {m["agent_id"]: m["name"] for m in group["members"]} | {m["owner_id"]: m["name"] for m in group["members"]}
    owners = {m["agent_id"]: m["owner_id"] for m in group["members"]}
    proposals = {}
    proposal_records = (group["departure_proposals"] if "departure_proposals" in group else
                        [s.to_dict() for s in await group_ref.collection("proposals").order_by("version").get()])
    for proposal in proposal_records:
        if left_at and proposal["created_at"] > left_at:
            continue
        proposals[proposal["id"]] = {**{k: proposal.get(k) for k in (
            "id", "version", "terms", "terms_digest", "note", "request_revision", "predecessor_id", "status",
            "created_at", "agreed_at")}, "evaluations": [], "decisions": [], "deliveries": []}

    def add(kind: str, record: dict, item: dict):
        """Records of a version created after the proposals were read appear on the next request."""
        if record.get("proposal_id") in proposals:
            proposals[record["proposal_id"]][kind].append(item)

    for e in (s.to_dict() for s in await group_ref.collection("evaluations").get()):
        if e["agent_id"] not in owners or (left_at and e["received_at"] > left_at):
            continue
        add("evaluations", e, {"name": names[e["agent_id"]], "owner_id": owners[e["agent_id"]],
                              **{k: e.get(k) for k in (
            "purpose", "verdict", "reasons", "received_at", "late", "a2a_task_id", "a2a_context_id",
            "message_id", "grant_revision", "context_revision")},
                              **({"reply_text": e["reply_text"]} if settings.inspect and e.get("reply_text") and
                                 owners[e["agent_id"]] == owner["id"] else {})})
    for d in (s.to_dict() for s in await group_ref.collection("decisions").get()):
        if d["owner_id"] not in names or (left_at and d["at"] > left_at):
            continue
        add("decisions", d, {"name": names[d["owner_id"]], "owner_id": d["owner_id"],
                             "decision": d["decision"], "reason": d.get("reason"), "at": d["at"]})
    outbox = (group["departure_outbox"] if "departure_outbox" in group else
              [{**s.to_dict(), "id": s.id} for s in await db.collection("outbox").where(filter=FieldFilter("group_id", "==", group_id)).get()])
    deliveries = [o for o in outbox if o["purpose"] in ("evaluate", "recheck") and o["agent_id"] in owners
                  and (not left_at or o["created_at"] <= left_at)]
    for o in deliveries:
        add("deliveries", o, {"name": o["name"], "owner_id": owners[o["agent_id"]],
                              **{k: o.get(k) for k in ("purpose", "status", "attempts", "last_error",
                                                       "created_at", "message_id", "task_id", "context_id")},
                              "task_sent": bool(o["task_id"])})
    events = [{k: value for k, value in s.to_dict().items()
               if k in ("seq", "at", "kind", "text", "from_state", "to_state", "strategy_id", "outcome",
                        "proposal_id", "step_id", "sources")}
              for s in await group_ref.collection("events").order_by("seq").get()]
    answers = {s.id: s.to_dict() for s in await group_ref.collection("planner_context").get()}
    asks = []
    for op in outbox:
        if op["purpose"] != "ask" or op["agent_id"] not in owners:
            continue
        op_id = op["id"]
        answer = answers.get(op_id, {})
        asks.append({"id": op_id, "member": op["name"], "owner_id": owners[op["agent_id"]],
                     "item": op["ask"]["item"], "field": op["ask"].get("field"),
                     "requested_at": op["created_at"], "at": answer.get("at"),
                     "status": answer.get("status", "pending"),
                     "answer": {k: answer[k] for k in ("busy", "limits") if k in answer}})
    asks.sort(key=lambda a: a["requested_at"])
    requests = sorted((s.to_dict() for s in await group_ref.collection("context_requests").get()
                       if s.to_dict()["agent_id"] in owners), key=lambda r: r["at"])
    public = ("id", "title", "domain", "domain_title", "icon", "proposal_fields", "request_fields", "request",
              "request_revision", "research_revision", "membership_revision", "retries", "state", "blocker", "blocker_kind", "round", "current_proposal_id",
              "current_version", "unknown_fields", "rechecking", "limits", "created_at", "updated_at")
    planning_view = None
    strategies = [snap.to_dict() for snap in await group_ref.collection("strategies").get()]
    steps = [snap.to_dict() for snap in await group_ref.collection("planning_steps").get()]
    planning_view = public_planning(group, strategies, steps)
    events = public_planning_events(group, events, strategies, steps)
    view = {"viewer": owner["id"], "group": {**{k: group.get(k) for k in public},
                                             "research_revision": group.get("research_revision", 0),
                                             "open_suggestion": open_suggestion(group),
                                             "members": [{k: m.get(k) for k in ("owner_id", "name", "role", "required",
                                                                                "joined", "shares", "withdrawn", "removed")}
                                                         for m in group["members"]]},
            "proposals": list(proposals.values()), "events": events, "planning": planning_view,
            "conversation": [{k: public_sources(v) if k == "sources" else v for k, v in s.to_dict().items() if k in
                              ("id", "role", "owner_id", "name", "text", "at", "sources", "request_draft", "request_revision", "proposal_version", "operation_id")}
                             for s in await group_ref.collection("conversation").order_by("at").get()],
            "planner_asks": asks,
            "context_requests": [{**{k: r.get(k) for k in ("id", "asker_id", "asker", "member", "item", "field",
                                                         "window_start", "window_end", "status", "reason", "at",
                                                         "answered_at")},
                                  "owner_id": owners[r["agent_id"]],
                                  "answer": {k: r["answer"][k] for k in ("item", "field", "busy", "limits")
                                             if k in (r.get("answer") or {})}} for r in requests]}
    left_at = next(m for m in group["members"] if m["owner_id"] == owner["id"]).get("withdrawn_at")
    if left_at:
        view["planning"] = None
        for key in ("conversation", "events", "context_requests"):
            view[key] = [item for item in view[key] if item["at"] <= left_at]
        for item in view["context_requests"]:
            if item.get("answered_at") and item["answered_at"] > left_at:
                item.update(answer={}, status="unavailable", reason="Result outside your membership", answered_at=None)
        view["planner_asks"] = [item for item in view["planner_asks"] if item["requested_at"] <= left_at]
        for item in view["planner_asks"]:
            if item.get("at") and item["at"] > left_at:
                item.update(answer={}, status="unavailable", at=None)
        for proposal in view["proposals"]:
            proposal["evaluations"] = [e for e in proposal["evaluations"] if e["received_at"] <= left_at]
            proposal["decisions"] = [d for d in proposal["decisions"] if d["at"] <= left_at]
    return view


INSPECTED_CALL_FIELDS = ("purpose", "model", "provider", "seconds", "prompt_tokens", "completion_tokens", "status",
                         "cause", "error", "correction_turn", "binding_turn", "rejected", "started_at", "at")


@app.get("/api/groups/{group_id}/model-calls")
async def group_model_calls(group_id: str, request: Request):
    """The under-the-hood inspector: timing, model, tokens, outcome and rejection reasons of the coordinator's
    model calls for a group, for its members only. Prompts, messages and outputs are never returned."""
    if not settings.inspect:
        raise HTTPException(404)
    db: AsyncClient = request.app.state.db
    owner = await owner_from(request, db)
    group = await member_view(db, group_id, owner["id"])
    left_at = next(m for m in group["members"] if m["owner_id"] == owner["id"]).get("withdrawn_at")
    calls = [{k: record[k] for k in INSPECTED_CALL_FIELDS if k in record}
             for record in (s.to_dict() for s in await db.collection("model_calls").where(
                 filter=FieldFilter("group_id", "==", group_id)).get())
             if record.get("status") != "intent" and record.get("at") and (not left_at or record["at"] <= left_at)]
    return {"calls": sorted(calls, key=lambda c: c["at"])}


@app.get("/api/owner/home")
async def owner_home(request: Request):
    """The owner's groups, the versions waiting for the owner's decision (exact terms, digest, and the terms of
    the version before), agreed plans the owner is asked to reopen, and invitations the owner's agent has not
    yet answered."""
    db: AsyncClient = request.app.state.db
    owner = await owner_from(request, db)
    groups, pending, reopen, invitations = [], [], [], []
    snaps = await db.collection("groups").where(
        filter=FieldFilter("member_owner_ids", "array_contains", owner["id"])).get()
    for snap in snaps:
        group = snap.to_dict()
        member = next(m for m in group["members"] if m["owner_id"] == owner["id"])
        if member.get("removed"):
            group = (await db.collection("groups").document(group["id"]).collection("departures")
                     .document(owner["id"]).get()).to_dict() or group
        group_ref = db.collection("groups").document(group["id"])
        pid = group.get("current_proposal_id")
        current = (next((p for p in group["departure_proposals"] if p["id"] == pid), None)
                   if "departure_proposals" in group else
                   (await group_ref.collection("proposals").document(pid).get()).to_dict() if pid else None)
        current_evaluations = [s.to_dict() for s in await group_ref.collection("evaluations").where(
            filter=FieldFilter("proposal_id", "==", pid)).get()] if pid else []
        current_decisions = [s.to_dict() for s in await group_ref.collection("decisions").where(
            filter=FieldFilter("proposal_id", "==", pid)).get()] if pid else []
        names = {m["agent_id"]: m for m in group["members"] if m["required"] and not m.get("withdrawn")}
        active_owners = {m["owner_id"] for m in names.values()}
        shared_evaluations = [{"owner_id": names[e["agent_id"]]["owner_id"], "name": names[e["agent_id"]]["name"],
                               **{k: e.get(k) for k in ("purpose", "verdict", "reasons", "late")}}
                              for e in current_evaluations if not e.get("late") and e["agent_id"] in names
                              and (not member.get("withdrawn_at") or e["received_at"] <= member["withdrawn_at"])]
        shared_decisions = [{"owner_id": d["owner_id"], "decision": d["decision"], "reason": d.get("reason")}
                            for d in current_decisions if d["owner_id"] in active_owners
                            and (not member.get("withdrawn_at") or d["at"] <= member["withdrawn_at"])]
        required = [m for m in group["members"] if m["required"]]
        if group["state"] == "Gathering":
            waiting = [m["name"] for m in required if not m["joined"]]
        elif group["state"] == "Evaluating" or group.get("rechecking"):
            purpose = "recheck" if group.get("rechecking") else "evaluate"
            checked = {e["owner_id"] for e in shared_evaluations if e["purpose"] == purpose}
            waiting = [m["name"] for m in required if m["owner_id"] not in checked]
        elif group["state"] == "AwaitingOwners":
            decided = {d["owner_id"] for d in shared_decisions}
            waiting = [m["name"] for m in required if m["owner_id"] not in decided]
        else:
            waiting = []
        groups.append({**{k: group.get(k) for k in ("id", "title", "domain", "domain_title", "icon", "state", "blocker",
                                                    "blocker_kind", "current_version", "current_proposal_id",
                                                    "rechecking", "updated_at", "proposal_fields")},
                       "terms": current["terms"] if current else None,
                       "suggested_request": bool(member["role"] == "organizer" and open_suggestion(group)),
                       "evaluations": shared_evaluations, "decisions": shared_decisions, "waiting_on": waiting,
                       "left": bool(member.get("withdrawn")),
                       "members": [{k: m.get(k) for k in ("owner_id", "name", "role", "joined", "withdrawn", "removed")} for m in group["members"]],
                       "organizer": next(m["owner_id"] for m in group["members"] if m["role"] == "organizer")})
        if group["state"] != "Closed" and not member["joined"] and not member.get("withdrawn"):
            invitations.append({"group_id": group["id"], "title": group["title"], "domain": group["domain"],
                                "fields": [f["name"] for f in group["proposal_fields"]]})
        if group["state"] == "Agreed" and group.get("reopen_requests", {}).get(owner["id"]) == pid:
            reopen.append({"group_id": group["id"], "group_title": group["title"], "version": group["current_version"],
                           "fields": group["proposal_fields"], "terms": current["terms"]})
        if group["state"] != "AwaitingOwners" or group.get("rechecking") or not member["required"] or member.get("withdrawn"):
            continue
        if (await group_ref.collection("decisions").document(f"{pid}.{owner['id']}").get()).exists:
            continue
        proposal = current
        previous = proposal.get("predecessor_id")
        previous = (await group_ref.collection("proposals").document(previous).get()).to_dict() if previous else None
        evaluation = (await group_ref.collection("evaluations").document(
            f"{pid}.evaluate.{member['agent_id']}").get()).to_dict()
        if evaluation["verdict"] != "acceptable":
            continue
        pending.append({"group_id": group["id"], "group_title": group["title"], "proposal_id": pid,
                        "proposal_version": proposal["version"], "terms": proposal["terms"],
                        "terms_digest": proposal["terms_digest"], "evaluation_id": evaluation["message_id"],
                        "evaluation": {"verdict": evaluation["verdict"], "reasons": evaluation["reasons"]},
                        "fields": group["proposal_fields"], "previous_terms": previous["terms"] if previous else None})
    groups.sort(key=lambda g: g["updated_at"], reverse=True)
    return {"groups": groups, "pending": pending, "reopen": reopen, "invitations": invitations}


async def run_lifecycle(request: Request, action, *args):
    try:
        result = await action(*args)
    except Conflict as exc:
        raise HTTPException(409, str(exc))
    ops, detail = result if isinstance(result, tuple) else (result or [], "")
    await request.app.state.dispatcher.enqueue_all(ops)
    return ops, detail


@app.post("/api/groups/{group_id}/join")
async def join_group(group_id: str, body: JoinBody, request: Request):
    """A member's agent joins, reporting the operation names its owner's grant permits."""
    owner = await owner_from(request, request.app.state.db)
    await run_lifecycle(request, request.app.state.lifecycle.join, group_id, owner["id"], body.operations)
    return {"joined": group_id}


@app.post("/api/groups/{group_id}/withdraw")
async def withdraw_group(group_id: str, request: Request):
    owner = await owner_from(request, request.app.state.db)
    await run_lifecycle(request, request.app.state.lifecycle.withdraw, group_id, owner["id"])
    return {"left": group_id}


@app.post("/api/groups/{group_id}/retry")
async def retry_group(group_id: str, request: Request):
    """The organizer applies a reviewed request before agreement and starts fresh checks."""
    owner = await owner_from(request, request.app.state.db)
    payload = await request.json()
    if "request" in payload and any(type(payload.get(k)) is not int for k in ("request_revision", "research_revision")):
        raise HTTPException(422, "The request or plan changed. Review it before applying.")
    body, domain = checked_request(payload.get("request", payload))
    group = await member_view(request.app.state.db, group_id, owner["id"])
    if domain["id"] != group["domain"]:
        raise HTTPException(422, {"errors": ["domain: the group type cannot change"]})
    await run_lifecycle(request, request.app.state.lifecycle.retry, group_id, owner["id"], body,
                        payload.get("request_revision"), payload.get("research_revision"))
    return {"retried": group_id}


@app.post("/api/groups/{group_id}/messages")
async def group_message(group_id: str, body: GroupMessageBody, request: Request):
    owner = await owner_from(request, request.app.state.db)
    view = await group_view(group_id, request)
    member = next(m for m in view["group"]["members"] if m["owner_id"] == owner["id"])
    if member.get("withdrawn"):
        raise HTTPException(409, "You left this group")
    if not body.message.strip():
        raise HTTPException(422, "Write a message first")
    if body.timezone and body.timezone not in available_timezones():
        raise HTTPException(422, "timezone: use an IANA timezone name")
    message_id = hashlib.sha256(f"{owner['id']}:{body.operation_id}".encode()).hexdigest() if body.operation_id else uuid.uuid4().hex
    records = request.app.state.lifecycle.group_ref(group_id).collection("conversation")
    recorded = await records.document(message_id).get()
    response_id = f"{message_id}-reply"
    response_snap = await records.document(response_id).get()
    if recorded.exists and recorded.get("text") != body.message.strip():
        raise HTTPException(409, "this message identifier already belongs to another message")
    if response_snap.exists:
        response = response_snap.to_dict()
        response["sources"] = public_sources(response.get("sources", []))
        return {"entries": [recorded.to_dict(), response], "request_draft": response.get("request_draft")}
    entries = [{"id": message_id, "role": "owner", "owner_id": owner["id"],
                "name": member["name"], "text": body.message.strip(), "operation_id": body.operation_id}]
    entries[0] = await request.app.state.lifecycle.append_conversation(group_id, owner["id"], entries[0])
    candidates = (await friends.listing(request.app.state.db, owner["id"]))["friends"]
    started = asyncio.get_running_loop().time()
    try:
        reply, revised, sources, membership_action = await asyncio.wait_for(
            conversation.answer(request.app.state.conversation_model,
                                {**view, "membership_candidates": candidates}, owner["id"], body.message,
                                speaker_zone=body.timezone),
            timeout=GROUP_MESSAGE_SECONDS)
    except TimeoutError:
        raise HTTPException(503, "Your message is saved, but the reply took too long. Check for a reply or retry this message.") from None
    if membership_action:
        try:
            remaining = max(0, GROUP_MESSAGE_SECONDS - (asyncio.get_running_loop().time() - started))
            ops, reply = await asyncio.wait_for(request.app.state.lifecycle.change_member(group_id, owner["id"],
                membership_action.action, membership_action.member, message_id), timeout=remaining)
            await request.app.state.dispatcher.enqueue_all(ops)
        except (MembershipBusy, TimeoutError):
            raise HTTPException(503, "Your message is saved, but the group is busy. Retry this message.") from None
        except Conflict as exc:
            reply = str(exc)
    if not membership_action and not revised and not sources and conversation.repeats_latest_line(view, reply):
        return {"entries": entries, "request_draft": None}
    response = {"id": response_id, "role": "coordinator", "owner_id": None,
                "name": "Coordinator", "text": reply, "sources": public_sources(sources), "operation_id": body.operation_id}
    if revised:
        response["request_draft"] = {"id": response["id"], "request": revised, "suggested_by": owner["id"],
                                     "request_revision": view["group"]["request_revision"],
                                     "research_revision": view["group"].get("research_revision", 0),
                                     "proposal_version": view["group"]["current_version"]}
    response = await request.app.state.lifecycle.append_conversation(group_id, owner["id"], response)
    entries.append(response)
    return {"entries": entries, "request_draft": response.get("request_draft")}


@app.post("/api/groups/{group_id}/request-drafts/{draft_id}/apply")
async def apply_request_draft(group_id: str, draft_id: str, request: Request):
    owner = await owner_from(request, request.app.state.db)
    await member_view(request.app.state.db, group_id, owner["id"])
    snap = await request.app.state.lifecycle.group_ref(group_id).collection("conversation").document(draft_id).get()
    draft = (snap.to_dict() or {}).get("request_draft")
    if not draft:
        raise HTTPException(404, "no revised request")
    body, _ = checked_request(draft["request"])
    await run_lifecycle(request, request.app.state.lifecycle.retry, group_id, owner["id"], body,
                        draft["request_revision"], draft.get("research_revision", 0))
    return {"retried": group_id}


@app.post("/api/groups/{group_id}/resume")
async def resume_group(group_id: str, request: Request):
    owner = await owner_from(request, request.app.state.db)
    await run_lifecycle(request, request.app.state.lifecycle.resume, group_id, owner["id"])
    return {"resumed": group_id}


@app.post("/api/groups/{group_id}/web-search")
async def set_web_search(group_id: str, body: WebSearchBody, request: Request):
    owner = await owner_from(request, request.app.state.db)
    _, revision = await run_lifecycle(request, request.app.state.lifecycle.set_web_search, group_id, owner["id"],
                                      body.enabled)
    return {"web_search": body.enabled, "research_revision": revision}


@app.post("/api/groups/{group_id}/close")
async def close_group(group_id: str, request: Request):
    owner = await owner_from(request, request.app.state.db)
    await run_lifecycle(request, request.app.state.lifecycle.close, group_id, owner["id"])
    return {"closed": group_id}


@app.post("/api/groups/{group_id}/decisions")
async def record_decision(group_id: str, body: DecisionBody, request: Request):
    owner = await owner_from(request, request.app.state.db)
    await run_lifecycle(request, request.app.state.lifecycle.record_decision, group_id, owner["id"],
                        body.model_dump())
    return {"recorded": body.decision, "proposal_version": body.proposal_version}


@app.post("/api/groups/{group_id}/context-changed")
async def context_changed(group_id: str, request: Request):
    """ContextChanged from a member's representative, sent with its owner's credential."""
    owner = await owner_from(request, request.app.state.db)
    body = await request.json()
    errors = validation_errors("context-changed.schema.json", body)
    if errors or body["group_id"] != group_id:
        raise HTTPException(422, f"invalid ContextChanged: {errors[:2] or 'group_id does not match'}")
    ops, detail = await run_lifecycle(request, request.app.state.lifecycle.record_context_change, group_id,
                                      owner["id"], body)
    group = (await request.app.state.lifecycle.group_ref(group_id).get()).to_dict()
    asked = group["state"] == "Agreed" and group.get("reopen_requests", {}).get(owner["id"]) == group["current_proposal_id"]
    return {"reevaluating": bool(ops), "asked_to_reopen": asked, "group_title": group["title"], "detail": detail}


@app.post("/api/groups/{group_id}/reopen")
async def reopen_group(group_id: str, body: ReopenBody, request: Request):
    """The owner whose inputs changed after Agreed confirms reopening, or keeps the agreed plan."""
    owner = await owner_from(request, request.app.state.db)
    ops, detail = await run_lifecycle(request, request.app.state.lifecycle.reopen, group_id, owner["id"], body.reopen)
    return {"reopening": bool(ops), "detail": detail}


@app.post("/api/groups/{group_id}/context-requests")
async def context_request(group_id: str, body: ContextRequestBody, request: Request):
    """A member asks another member's representative for one item of context over A2A (RequestContext).

    The representative answers from a deterministic projection without waiting for a person, so the
    call waits for the final task. Only the outcome is stored with the group.
    """
    db: AsyncClient = request.app.state.db
    owner = await owner_from(request, db)
    message_id = str(uuid.uuid4())
    message = {"schema_version": "1", "message_id": message_id, "group_id": group_id, "type": "RequestContext",
               "correlation_id": message_id, **body.model_dump(exclude={"member"}, exclude_none=True)}
    errors = validation_errors("request-context.schema.json", message)
    if errors:
        raise HTTPException(422, f"invalid RequestContext: {errors[:2]}")
    lifecycle: Lifecycle = request.app.state.lifecycle
    try:
        record = await lifecycle.admit_context_request(group_id, owner["id"], body.model_dump())
    except Conflict as exc:
        raise HTTPException(409, str(exc))
    except RateLimited as exc:
        raise HTTPException(429, str(exc))
    agent = (await db.collection("agents").document(record["agent_id"]).get()).to_dict()
    answer, reason = None, None
    try:
        task = await request.app.state.a2a.send(agent, message, wait=True)
    except AgentUnavailable:
        status, reason = "unavailable", "agent unavailable"
    else:
        if task.status.state == TaskState.TASK_STATE_COMPLETED:
            answer = answer_from(task)
            invalid = validation_errors("context-answer.schema.json", answer) if answer else ["no answer"]
            if invalid or answer["correlation_id"] != message_id:
                status, reason, answer = "unavailable", "the answer did not match the request", None
            else:
                status = "answered"
                answer = {k: answer[k] for k in ("item", "field", "busy", "limits") if k in answer}
        elif task.status.state == TaskState.TASK_STATE_REJECTED:
            status, reason = "refused", "agent refused the request"
        else:
            status, reason = "unavailable", f"task ended as {TaskState.Name(task.status.state)}"
    return await lifecycle.record_context_outcome(group_id, record, status, answer, reason)


@app.post("/tasks/dispatch")
async def dispatch(body: DispatchBody, request: Request):
    if settings.task_queue != "cloud":
        raise HTTPException(404)
    verify_cloud_task(request, settings)
    await request.app.state.dispatcher.run(body.op_id)
    return {"ok": True}


@app.post("/tasks/sweep")
async def sweep(request: Request):
    if settings.task_queue != "cloud":
        raise HTTPException(404)
    verify_cloud_task(request, settings)
    await request.app.state.dispatcher.sweep(idle=timedelta(seconds=IDLE_SECONDS))
    return {"ok": True}
