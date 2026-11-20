"""Coordinator API: shared group state, owner decisions, outbox task handler, and the group web UI."""

import logging
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google.cloud.firestore import AsyncClient
from google.cloud.firestore_v1 import FieldFilter
from pydantic import BaseModel, Field

from coordinator.app.a2a_client import A2AParticipantClient
from coordinator.app.auth import owner_from, verify_cloud_task
from coordinator.app.lifecycle import Conflict, Lifecycle
from coordinator.app.outbox import Dispatcher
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
    app.state.db, app.state.lifecycle, app.state.dispatcher = db, lifecycle, dispatcher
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
    public = ("id", "title", "purpose", "domain_title", "state", "blocker", "round", "current_proposal_id",
              "current_version", "rechecking", "simulated", "limits", "updated_at")
    return {"group": {**{k: group.get(k) for k in public},
                      "members": [{k: m[k] for k in ("name", "role", "required")} for m in group["members"]]},
            "proposals": list(proposals.values()), "events": events}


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
    pending = []
    groups = await db.collection("groups").where(
        filter=FieldFilter("member_owner_ids", "array_contains", owner["id"])).get()
    for snap in groups:
        group = snap.to_dict()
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
    return {"pending": pending}


@app.post("/api/groups/{group_id}/decisions")
async def record_decision(group_id: str, body: DecisionBody, request: Request):
    owner = await owner_from(request, request.app.state.db)
    try:
        ops = await request.app.state.lifecycle.record_decision(group_id, owner["id"], body.model_dump())
    except Conflict as exc:
        raise HTTPException(409, str(exc))
    await request.app.state.dispatcher.enqueue_all(ops)
    return {"recorded": body.decision, "proposal_version": body.proposal_version}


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
