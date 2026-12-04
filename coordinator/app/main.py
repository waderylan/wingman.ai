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
from zoneinfo import available_timezones

from fastapi import FastAPI, HTTPException, Path, Request
from google.cloud.firestore import AsyncClient
from google.cloud.firestore_v1 import FieldFilter

from a2a.types import TaskState

from coordinator.app.api_models import (
    OWNER_ID_PATTERN, AgentBody, ContextRequestBody, DecisionBody, DispatchBody, EnrollmentBody,
    FriendRequestBody, GroupMessageBody, JoinBody, ModelQuotaBody, ReopenBody, SkipAnswerBody, WebSearchBody,
)
from coordinator.app.views import group_view as build_group_view, member_view, owner_home as build_owner_home, owner_sync
from coordinator.app.a2a_client import A2AParticipantClient, AgentUnavailable, answer_from
from coordinator.app import conversation, enrollment, friends
from coordinator.app.auth import owner_from, verify_cloud_task, verify_enrollment
from coordinator.app.lifecycle import Lifecycle
from coordinator.app.lifecycle_rules import Conflict, MembershipBusy, RateLimited
from coordinator.app.model_client import CoordinatorModel
from coordinator.app.provider_quota import configured_quota
from shared.models.quota import QuotaUnavailable, RemoteQuota
from coordinator.app.outbox import DRAFT_SECONDS, Dispatcher
from coordinator.app.proposals import domains, request_errors
from schemas.validation import validation_errors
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


@app.post("/internal/model-quota")
async def reserve_model_quota(body: ModelQuotaBody, request: Request):
    verify_enrollment(request, settings)
    quota = configured_quota(request.app.state.db)
    if isinstance(quota, RemoteQuota) and request.headers.get("X-Model-Quota-Forwarded"):
        raise HTTPException(503, "Shared provider admission has a forwarding cycle")
    try:
        allowed = (await quota.reserve(body.provider, body.identity, forwarded=True) if isinstance(quota, RemoteQuota)
                   else await quota.reserve(body.provider, body.identity))
    except QuotaUnavailable:
        raise HTTPException(503, "Shared provider admission is unavailable") from None
    return {"allowed": allowed}


@app.get("/health")
async def health(request: Request):
    await request.app.state.db.collection("owners").limit(1).get()
    return {"status": "ready", "runtime": request.app.state.runtime, "project": settings.project}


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
    db = request.app.state.db
    owner = await owner_from(request, db)
    group = await member_view(db, group_id, owner["id"])
    return await build_group_view(db, group_id, owner, group, inspect=settings.inspect)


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
    db = request.app.state.db
    owner = await owner_from(request, db)
    return await build_owner_home(db, owner)


@app.get("/api/owner/sync")
async def sync_owner(request: Request, since: str | None = None):
    db = request.app.state.db
    return await owner_sync(db, await owner_from(request, db), since)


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
    response_id = f"{message_id}-reply"
    lifecycle = request.app.state.lifecycle
    entry = {"id": message_id, "role": "owner", "owner_id": owner["id"],
             "name": member["name"], "text": body.message.strip(), "operation_id": body.operation_id}
    try:
        claim = await lifecycle.claim_conversation(group_id, owner["id"], entry, body.timezone,
                                                    GROUP_MESSAGE_SECONDS + 15)
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from None
    if claim["status"] == "busy":
        raise HTTPException(503, "Your message is saved and its reply is being prepared. Retry this message.")
    entries = [claim["owner"]]
    if claim["status"] == "done":
        response = claim.get("response")
        if response:
            response["sources"] = public_sources(response.get("sources", []))
            entries.append(response)
        return {"entries": entries, "request_draft": response.get("request_draft") if response else None}
    generation = claim["generation"]
    started = asyncio.get_running_loop().time()
    try:
        candidates = (await friends.listing(request.app.state.db, owner["id"]))["friends"]
        reply, revised, sources, membership_action = await asyncio.wait_for(
            conversation.answer(request.app.state.conversation_model,
                                {**view, "membership_candidates": candidates}, owner["id"], entry["text"],
                                speaker_zone=body.timezone),
            timeout=max(0, GROUP_MESSAGE_SECONDS - (asyncio.get_running_loop().time() - started)))
        if membership_action:
            try:
                remaining = max(0, GROUP_MESSAGE_SECONDS - (asyncio.get_running_loop().time() - started))
                ops, reply = await asyncio.wait_for(lifecycle.change_member(group_id, owner["id"],
                    membership_action.action, membership_action.member, message_id, generation), timeout=remaining)
                await request.app.state.dispatcher.enqueue_all(ops)
            except (MembershipBusy, TimeoutError):
                raise HTTPException(503, "Your message is saved, but the group is busy. Retry this message.") from None
            except Conflict as exc:
                reply = str(exc)
        response = None
        if membership_action or revised or sources or not conversation.repeats_latest_line(view, reply):
            response = {"id": response_id, "role": "coordinator", "owner_id": None,
                        "name": "Coordinator", "text": reply, "sources": public_sources(sources), "operation_id": body.operation_id}
            if revised:
                response["request_draft"] = {"id": response["id"], "request": revised, "suggested_by": owner["id"],
                                             "request_revision": view["group"]["request_revision"],
                                             "research_revision": view["group"].get("research_revision", 0),
                                             "proposal_version": view["group"]["current_version"]}
        try:
            response = await lifecycle.complete_conversation(group_id, owner["id"], message_id, generation, response)
        except (MembershipBusy, Conflict):
            raise HTTPException(503, "Your message is saved. Check for a reply or retry this message.") from None
        if response:
            entries.append(response)
        return {"entries": entries, "request_draft": response.get("request_draft") if response else None}
    except TimeoutError:
        raise HTTPException(503, "Your message is saved, but the reply took too long. Check for a reply or retry this message.") from None
    finally:
        await asyncio.shield(lifecycle.release_conversation(group_id, message_id, generation))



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


@app.post("/api/groups/{group_id}/skip-answer")
async def skip_answer(group_id: str, body: SkipAnswerBody, request: Request):
    """The organizer stops waiting for a member's answer; the member's check counts as an objection."""
    owner = await owner_from(request, request.app.state.db)
    await run_lifecycle(request, request.app.state.lifecycle.skip_answer, group_id, owner["id"], body.member)
    return {"skipped": body.member}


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
