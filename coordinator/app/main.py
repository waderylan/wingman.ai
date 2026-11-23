"""Coordinator API: shared group state, owner decisions, context changes and requests, outbox task
handler, and the group web UI."""

import logging
import uuid
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google.cloud.firestore import AsyncClient
from google.cloud.firestore_v1 import FieldFilter
from pydantic import BaseModel, Field

from a2a.types import TaskState

from coordinator.app.a2a_client import A2AParticipantClient, AgentUnavailable, answer_from
from coordinator.app.auth import owner_from, verify_cloud_task
from coordinator.app.lifecycle import Conflict, Lifecycle, RateLimited
from coordinator.app.outbox import Dispatcher, status_text
from coordinator.app.schemas import validation_errors
from coordinator.app.settings import load_settings
from coordinator.app.tasks import CloudTasksQueue, LocalTaskQueue

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("a2a").setLevel(logging.WARNING)
settings = load_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    db = AsyncClient(project=settings.project, database=settings.database)
    lifecycle = Lifecycle(db)
    dispatcher = Dispatcher(db, lifecycle, A2AParticipantClient())
    queue = LocalTaskQueue(dispatcher.run) if settings.task_queue == "local" else CloudTasksQueue(settings)
    dispatcher.enqueue = queue.enqueue
    app.state.db, app.state.lifecycle, app.state.dispatcher, app.state.a2a = db, lifecycle, dispatcher, dispatcher.a2a
    await dispatcher.sweep()
    yield
    await queue.close()


app = FastAPI(title="Coordinator", lifespan=lifespan)


class DecisionBody(BaseModel):
    proposal_id: str = Field(max_length=128)
    proposal_version: int = Field(ge=1)
    terms_digest: str = Field(pattern="^[0-9a-f]{64}$")
    evaluation_id: str = Field(max_length=128)
    decision: Literal["approve", "reject"]
    operation_id: str = Field(max_length=256)


class DispatchBody(BaseModel):
    op_id: str = Field(max_length=512)


class OptionBody(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    terms: dict


class ResumeBody(BaseModel):
    option: OptionBody | None = None


class ContextRequestBody(BaseModel):
    member: str = Field(max_length=128, description="owner id of the member whose representative is asked")
    item: Literal["availability", "limit"]
    field: str | None = Field(default=None, max_length=64)
    window_start: str | None = Field(default=None, max_length=64)
    window_end: str | None = Field(default=None, max_length=64)


@app.get("/api/groups")
async def list_groups(request: Request):
    snaps = await request.app.state.db.collection("groups").get()
    return {"groups": [{"id": s.id, "title": s.get("title"), "state": s.get("state")} for s in snaps]}


@app.get("/api/groups/{group_id}")
async def group_view(group_id: str, request: Request):
    """Shared group state: proposals, permitted evaluation fields, decisions, deliveries, and activity."""
    db: AsyncClient = request.app.state.db
    group_ref = db.collection("groups").document(group_id)
    snap = await group_ref.get()
    if not snap.exists:
        raise HTTPException(404, "no such group")
    group = snap.to_dict()
    names = {m["agent_id"]: m["name"] for m in group["members"]} | {m["owner_id"]: m["name"] for m in group["members"]}
    proposals = {s.id: {**s.to_dict(), "evaluations": [], "decisions": [], "deliveries": []}
                 for s in await group_ref.collection("proposals").order_by("version").get()}
    for s in await group_ref.collection("evaluations").get():
        e = s.to_dict()
        proposals[e["proposal_id"]]["evaluations"].append(
            {"name": names[e["agent_id"]], **{k: e[k] for k in ("purpose", "verdict", "reasons", "received_at", "late",
                                                                  "a2a_task_id", "context_revision")}})
    for s in await group_ref.collection("decisions").get():
        d = s.to_dict()
        proposals[d["proposal_id"]]["decisions"].append({"name": names[d["owner_id"]], "decision": d["decision"],
                                                         "at": d["at"]})
    for s in await db.collection("outbox").where(filter=FieldFilter("group_id", "==", group_id)).get():
        o = s.to_dict()
        proposals[o["proposal_id"]]["deliveries"].append(
            {"name": o["name"], **{k: o[k] for k in ("purpose", "status", "attempts", "last_error")},
             "task_sent": bool(o["task_id"])})
    events = [s.to_dict() for s in await group_ref.collection("events").order_by("seq").get()]
    requests = sorted((s.to_dict() for s in await group_ref.collection("context_requests").get()), key=lambda r: r["at"])
    public = ("id", "title", "purpose", "domain_title", "state", "blocker", "round", "current_proposal_id",
              "current_version", "rechecking", "simulated", "limits", "updated_at")
    return {"group": {**{k: group.get(k) for k in public},
                      "members": [{k: m[k] for k in ("name", "role", "required")} for m in group["members"]]},
            "proposals": list(proposals.values()), "events": events,
            "context_requests": [{k: r.get(k) for k in ("asker", "member", "item", "field", "window_start", "window_end",
                                                         "status", "answer", "reason", "at")} for r in requests]}


@app.post("/api/groups/{group_id}/start")
async def start_group(group_id: str, request: Request):
    owner = await owner_from(request, request.app.state.db)
    try:
        ops = await request.app.state.lifecycle.start(group_id, owner["id"])
    except Conflict as exc:
        raise HTTPException(409, str(exc))
    await request.app.state.dispatcher.enqueue_all(ops)
    return {"started": group_id}


@app.get("/api/owner/pending")
async def owner_pending(request: Request):
    """Proposal versions waiting for this owner's decision, with the exact terms and their digest."""
    db: AsyncClient = request.app.state.db
    owner = await owner_from(request, db)
    pending, current = [], {}
    groups = await db.collection("groups").where(
        filter=FieldFilter("member_owner_ids", "array_contains", owner["id"])).get()
    for snap in groups:
        group = snap.to_dict()
        current[group["id"]] = {k: group.get(k) for k in ("state", "current_proposal_id", "current_version")}
        member = next(m for m in group["members"] if m["owner_id"] == owner["id"])
        if group["state"] != "AwaitingOwners" or group.get("rechecking") or not member["required"]:
            continue
        group_ref = db.collection("groups").document(group["id"])
        pid = group["current_proposal_id"]
        if (await group_ref.collection("decisions").document(f"{pid}.{owner['id']}").get()).exists:
            continue
        proposal = (await group_ref.collection("proposals").document(pid).get()).to_dict()
        evaluation = (await group_ref.collection("evaluations").document(
            f"{pid}.evaluate.{member['agent_id']}").get()).to_dict()
        pending.append({"group_id": group["id"], "group_title": group["title"], "proposal_id": pid,
                        "proposal_version": proposal["version"], "terms": proposal["terms"],
                        "terms_digest": proposal["terms_digest"], "evaluation_id": evaluation["message_id"],
                        "evaluation": {"verdict": evaluation["verdict"], "reasons": evaluation["reasons"]}})
    return {"pending": pending, "groups": current}


@app.post("/api/groups/{group_id}/decisions")
async def record_decision(group_id: str, body: DecisionBody, request: Request):
    owner = await owner_from(request, request.app.state.db)
    try:
        ops = await request.app.state.lifecycle.record_decision(group_id, owner["id"], body.model_dump())
    except Conflict as exc:
        raise HTTPException(409, str(exc))
    await request.app.state.dispatcher.enqueue_all(ops)
    return {"recorded": body.decision, "proposal_version": body.proposal_version}


@app.post("/api/groups/{group_id}/context-changed")
async def context_changed(group_id: str, request: Request):
    """ContextChanged from a member's representative, sent with its owner's credential."""
    owner = await owner_from(request, request.app.state.db)
    body = await request.json()
    errors = validation_errors("context-changed.schema.json", body)
    if errors or body["group_id"] != group_id:
        raise HTTPException(422, f"invalid ContextChanged: {errors[:2] or 'group_id does not match'}")
    try:
        ops, detail = await request.app.state.lifecycle.record_context_change(group_id, owner["id"], body)
    except Conflict as exc:
        raise HTTPException(409, str(exc))
    await request.app.state.dispatcher.enqueue_all(ops)
    return {"reevaluating": bool(ops), "detail": detail}


@app.post("/api/groups/{group_id}/resume")
async def resume_group(group_id: str, body: ResumeBody, request: Request):
    owner = await owner_from(request, request.app.state.db)
    option = body.option.model_dump() if body.option else None
    try:
        ops = await request.app.state.lifecycle.resume(group_id, owner["id"], option)
    except Conflict as exc:
        raise HTTPException(409, str(exc))
    await request.app.state.dispatcher.enqueue_all(ops)
    return {"resumed": group_id}


@app.post("/api/groups/{group_id}/context-requests")
async def context_request(group_id: str, body: ContextRequestBody, request: Request):
    """A member asks another member's representative for one item of context over A2A (RequestContext).

    The representative answers from a deterministic projection without waiting for a person, so the
    call waits for the final task. The outcome is shared on the group page.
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
    except AgentUnavailable as exc:
        status, reason = "unavailable", f"agent unavailable ({exc})"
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
            status, reason = "refused", status_text(task) or "refused"
        else:
            status, reason = "unavailable", f"task ended as {TaskState.Name(task.status.state)}"
    await lifecycle.record_context_outcome(group_id, record, status, answer, reason)
    return {"status": status, "answer": answer, "reason": reason}


@app.post("/tasks/dispatch")
async def dispatch(body: DispatchBody, request: Request):
    if settings.task_queue != "cloud":
        raise HTTPException(404)
    verify_cloud_task(request, settings)
    await request.app.state.dispatcher.run(body.op_id)
    return {"ok": True}


if (settings.web_dist / "index.html").exists():
    app.mount("/assets", StaticFiles(directory=settings.web_dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def web_ui(path: str):
        if path.startswith(("api/", "tasks/")):
            raise HTTPException(404)
        return FileResponse(settings.web_dist / "index.html")
