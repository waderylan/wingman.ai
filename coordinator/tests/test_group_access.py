"""The coordinator API answers owners' agents only, by owner bearer credential: directory, create with request
validation, invitations and joining, and member-only group views (Firestore emulator; skipped without
FIRESTORE_EMULATOR_HOST)."""

import asyncio
import hashlib
import json
import os
import uuid
from types import SimpleNamespace
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from a2a.helpers import new_text_part
from a2a.types import Artifact, Message, Role, Task, TaskState, TaskStatus
from google.cloud.firestore import AsyncClient

from coordinator.app.friends import friendship, friendship_id
from coordinator.app.lifecycle import Lifecycle
from coordinator.app.main import app
from coordinator.app.outbox import Dispatcher
from coordinator.tests.groups import all_evaluate, decide, evaluating, request

pytestmark = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs the Firestore emulator")


class NoQueue:
    async def enqueue_all(self, ops):
        pass


@pytest.fixture
def client(monkeypatch):
    @asynccontextmanager
    async def test_store(app):
        app.state.db = AsyncClient(project=f"test-{uuid.uuid4().hex[:8]}")
        app.state.lifecycle = Lifecycle(app.state.db)
        app.state.dispatcher = NoQueue()
        for owner in ("a", "b", "eve"):
            await app.state.db.collection("owners").document(owner).set({
                "name": owner.title(), "token_hash": hashlib.sha256(f"{owner}-token".encode()).hexdigest()})
            await app.state.db.collection("agents").document(f"rep-{owner}").set({"owner_id": owner})
        for one, other in (("a", "b"), ("b", "eve")):
            await app.state.db.collection("friendships").document(friendship_id(one, other)).set(
                friendship(one, other, one, "accepted"))
        yield

    monkeypatch.setattr(app.router, "lifespan_context", test_store)
    with TestClient(app, base_url="http://127.0.0.1:8010") as http:
        yield http


def as_(owner: str) -> dict:
    return {"Authorization": f"Bearer {owner}-token"}


def test_closed_group_has_no_actionable_invitation_and_rejects_late_join(client):
    g = client.post("/api/groups", headers=as_("a"), json=request()).json()["id"]
    assert [item["group_id"] for item in client.get("/api/owner/home", headers=as_("b")).json()["invitations"]] == [g]
    assert client.post(f"/api/groups/{g}/close", headers=as_("a")).status_code == 200
    assert client.get("/api/owner/home", headers=as_("b")).json()["invitations"] == []
    late = client.post(f"/api/groups/{g}/join", headers=as_("b"), json={"operations": ["verdict"]})
    assert late.status_code == 409 and "closed" in late.json()["detail"]
    saved = client.get(f"/api/groups/{g}", headers=as_("a")).json()["group"]
    assert saved["state"] == "Closed" and not next(m for m in saved["members"] if m["owner_id"] == "b")["joined"]


def test_saved_replacement_refresh_reaches_real_owner_api_and_rechecks_current_proposal(client, tmp_path):
    import httpx
    from representative.agent.context_changes import PlanningRefresh
    from representative.coordinator_client import CoordinatorOwnerAPI
    from schemas.validation import validation_errors
    async def scenario():
        lifecycle = client.app.state.lifecycle
        g, _ = await evaluating(lifecycle)
        await all_evaluate(lifecycle, g, 1)
        api = CoordinatorOwnerAPI("http://127.0.0.1:8010", "a-token")
        await api.close()
        api._http = httpx.AsyncClient(transport=httpx.ASGITransport(app=client.app),
                                      base_url="http://127.0.0.1:8010", headers=as_("a"))
        try:
            refresh = PlanningRefresh(tmp_path, api)
            refresh.begin()
            send = refresh._send_pending
            async def checked_send():
                [message] = refresh._pending().values()
                assert validation_errors("context-changed.schema.json", message) == []
                return await send()
            refresh._send_pending = checked_send
            await refresh.resume()
            saved = (await lifecycle.group_ref(g).get()).to_dict()
            assert saved["state"] == "Evaluating" and saved["current_version"] == 2
            assert refresh.intent() == {}
        finally:
            await api.close()
    client.portal.call(scenario)


def test_closed_group_preserves_owner_sharing_control_and_recovers_pending_revocation(client, tmp_path):
    import httpx
    from coordinator.app.proposals import domains
    from representative.agent.membership import Membership
    from representative.coordinator_client import CoordinatorOwnerAPI
    async def scenario():
        lifecycle = client.app.state.lifecycle
        g, _ = await lifecycle.create({"id": "a", "name": "A", "agent_id": "rep-a"}, request(),
            domains()["plan"],
            [{"id": "b", "name": "B", "agent_id": "rep-b"}])
        api = CoordinatorOwnerAPI("http://127.0.0.1:8010", "a-token")
        await api.close()
        api._http = httpx.AsyncClient(transport=httpx.ASGITransport(app=client.app),
                                      base_url="http://127.0.0.1:8010", headers=as_("a"))
        try:
            grants = tmp_path / "grants.json"
            sharing = tmp_path / "sharing.json"
            membership = Membership(api, grants, sharing)
            await membership.sync(await api.home())
            await api.action(g, "close")
            before = {s.id: s.to_dict() for s in await lifecycle.db.collection("outbox").get()}
            await membership.share(g, ["verdict"])
            narrowed = (await lifecycle.group_ref(g).get()).to_dict()
            assert narrowed["state"] == "Closed"
            assert next(m for m in narrowed["members"] if m["owner_id"] == "a")["shares"] == ["verdict"]
            join = api.join
            async def lost_ack(group_id, operations):
                await join(group_id, operations)
                raise httpx.ReadError("simulated lost acknowledgement of sharing revocation")
            api.join = lost_ack
            with pytest.raises(httpx.ReadError):
                await membership.share(g, [])
            pending = json.loads(grants.read_text())[g]
            assert pending["pending_operations"] == [] and pending["operations"] == ["verdict"]
            api.join = join
            restarted = Membership(api, grants, sharing)
            assert await restarted.sync(await api.home()) == [g]
            saved = (await lifecycle.group_ref(g).get()).to_dict()
            own = next(m for m in saved["members"] if m["owner_id"] == "a")
            assert saved["state"] == "Closed" and own["joined"] and own["shares"] == []
            local = json.loads(grants.read_text())[g]
            assert local["operations"] == [] and "pending_operations" not in local
            assert {s.id: s.to_dict() for s in await lifecycle.db.collection("outbox").get()} == before
        finally:
            await api.close()
    client.portal.call(scenario)


def test_message_deadline_preserves_one_owner_entry_and_allows_same_operation_retry(client, monkeypatch):
    import coordinator.app.main as main_module
    from coordinator.app import conversation
    calls = []

    async def answer(*args, **kwargs):
        calls.append(True)
        if len(calls) == 1:
            await asyncio.sleep(10)
        return "The request is saved; no approvals are recorded.", None, [], None

    async def friends(*args):
        return {"friends": []}

    monkeypatch.setattr(main_module, "GROUP_MESSAGE_SECONDS", 0.01)
    monkeypatch.setattr(conversation, "answer", answer)
    client.app.state.conversation_model = object()
    created = client.post("/api/groups", headers=as_("a"), json=request()).json()["id"]
    monkeypatch.setattr(main_module.friends, "listing", friends)
    route = f"/api/groups/{created}"
    payload = {"message": "What still needs to happen?", "operation_id": "bounded-message-01"}
    first = client.post(route + "/messages", headers=as_("a"), json=payload)
    assert first.status_code == 503 and "saved" in first.json()["detail"]
    saved = client.get(route, headers=as_("a")).json()["conversation"]
    assert len(saved) == 1 and saved[0]["role"] == "owner"
    recovered = client.post(route + "/messages", headers=as_("a"), json=payload)
    assert recovered.status_code == 200
    assert client.post(route + "/messages", headers=as_("a"), json=payload).json() == recovered.json()
    assert len(client.get(route, headers=as_("a")).json()["conversation"]) == 2
    assert len(calls) == 2


def test_an_unchanged_status_is_not_posted_again_after_the_next_message(client, monkeypatch):
    from coordinator.app import conversation

    async def answer(*args, **kwargs):
        return "Everyone approved the plan.", None, [], None

    monkeypatch.setattr(conversation, "answer", answer)
    client.app.state.conversation_model = object()
    route = f"/api/groups/{client.post('/api/groups', headers=as_('a'), json=request()).json()['id']}"
    first = client.post(route + "/messages", headers=as_("a"), json={"message": "Sounds great", "operation_id": "message-one"})
    second = client.post(route + "/messages", headers=as_("a"), json={"message": "See you there", "operation_id": "message-two"})
    assert [e["role"] for e in first.json()["entries"]] == ["owner", "coordinator"]
    assert [e["role"] for e in second.json()["entries"]] == ["owner"]
    texts = [(e["role"], e["text"]) for e in client.get(route, headers=as_("a")).json()["conversation"]]
    assert texts == [("owner", "Sounds great"), ("coordinator", "Everyone approved the plan."), ("owner", "See you there")]


def test_every_route_needs_an_owner_credential(client):
    for method, path in (("get", "/api/users"), ("get", "/api/owner/home"), ("post", "/api/groups"),
                         ("get", "/api/groups/g"), ("post", "/api/groups/g/close"), ("get", "/api/friends"),
                         ("post", "/api/friends/b/accept"), ("delete", "/api/friends/b")):
        assert getattr(client, method)(path).status_code == 401, path
    assert client.post("/api/friends/requests", json={"username": "b"}).status_code == 401
    assert client.get("/api/users", headers={"Authorization": "Bearer forged"}).status_code == 401
    assert client.post("/api/session", json={"owner_id": "a", "password": "a"}).status_code in (404, 405)
    assert client.get("/groups/g").status_code == 404  # the coordinator serves no pages


def test_create_validates_the_request_and_invites_platform_users_only(client):
    bad = client.post("/api/groups", headers=as_("a"), json={**request(), "values": {"activity": "Stats"}})
    assert bad.status_code == 422 and "earliest: required" in bad.json()["detail"]["errors"]
    unknown = client.post("/api/groups", headers=as_("a"), json={**request(), "invitees": ["mallory"]})
    assert unknown.status_code == 422 and "no user 'mallory'" in unknown.json()["detail"]["errors"][0]
    alone = client.post("/api/groups", headers=as_("a"), json={**request(), "invitees": ["a"]})
    assert alone.status_code == 422
    stranger = client.post("/api/groups", headers=as_("a"), json={**request(), "invitees": ["b", "eve"]})
    assert stranger.status_code == 422 and stranger.json()["detail"]["errors"] == ["invitees: Eve isn't your friend yet"]

    group_id = client.post("/api/groups", headers=as_("a"), json=request()).json()["id"]
    home = client.get("/api/owner/home", headers=as_("b")).json()
    assert [i["group_id"] for i in home["invitations"]] == [group_id]
    assert [g["state"] for g in home["groups"]] == ["Gathering"]
    assert client.get("/api/owner/home", headers=as_("eve")).json()["groups"] == []
    assert client.get(f"/api/groups/{group_id}", headers=as_("eve")).status_code == 403
    assert client.post(f"/api/groups/{group_id}/join", headers=as_("eve"), json={"operations": []}).status_code == 409

    assert client.post(f"/api/groups/{group_id}/join", headers=as_("b"),
                       json={"operations": ["verdict", "reason_categories"]}).status_code == 200
    assert client.get("/api/owner/home", headers=as_("b")).json()["invitations"] == []
    view = client.get(f"/api/groups/{group_id}", headers=as_("b")).json()
    assert view["viewer"] == "b" and view["group"]["request"]["values"]["activity"] == "Stats"
    assert [(m["owner_id"], m["joined"]) for m in view["group"]["members"]] == [("a", False), ("b", True)]
    assert "agent_id" not in view["group"]["members"][0]


def listed(client, owner: str) -> dict:
    return client.get("/api/friends", headers=as_(owner)).json()


def test_friend_requests_are_accepted_declined_cancelled_and_removed(client):
    people = lambda owner, key: [p["id"] for p in listed(client, owner)[key]]
    assert [u["id"] for u in client.get("/api/users", headers=as_("a")).json()["users"]] == ["b"]
    assert [u["id"] for u in client.get("/api/users", headers=as_("b")).json()["users"]] == ["a", "eve"]

    ask = lambda owner, username: client.post("/api/friends/requests", headers=as_(owner), json={"username": username})
    assert ask("a", "eve").json() == {"status": "requested", "friend": {"id": "eve", "name": "Eve"}}
    assert ask("a", "eve").json()["status"] == "requested"
    assert people("a", "outgoing") == ["eve"] and people("eve", "incoming") == ["a"]
    assert client.post("/api/friends/eve/accept", headers=as_("a")).status_code == 404

    assert client.post("/api/friends/a/accept", headers=as_("eve")).json() == {"friend": {"id": "a", "name": "A"}}
    assert people("a", "friends") == ["b", "eve"] and listed(client, "a")["outgoing"] == []
    assert [u["id"] for u in client.get("/api/users", headers=as_("eve")).json()["users"]] == ["a", "b"]
    assert client.post("/api/friends/a/accept", headers=as_("eve")).status_code == 200
    again = ask("a", "eve")
    assert again.status_code == 409 and "already friends" in again.json()["detail"]

    assert client.delete("/api/friends/eve", headers=as_("a")).json() == {"removed": "eve"}
    assert people("eve", "friends") == ["b"]
    assert client.delete("/api/friends/eve", headers=as_("a")).status_code == 404

    ask("a", "eve")
    assert client.delete("/api/friends/a", headers=as_("eve")).status_code == 200
    assert people("a", "outgoing") == [] and people("eve", "incoming") == []
    ask("a", "eve")
    assert client.delete("/api/friends/eve", headers=as_("a")).status_code == 200
    assert listed(client, "eve")["incoming"] == []

    assert ask("a", "a").status_code == 422
    missing = ask("a", "mallory")
    assert missing.status_code == 404 and "mallory" in missing.json()["detail"]
    assert ask("a", "Bad/Id").status_code == 404
    assert client.delete("/api/friends/Bad..Id", headers=as_("a")).status_code == 404


def test_friend_requests_are_limited_per_owner_including_unknown_usernames(client, monkeypatch):
    monkeypatch.setattr("coordinator.app.friends.MAX_FRIEND_REQUESTS_PER_HOUR", 3)
    ask = lambda owner, username: client.post("/api/friends/requests", headers=as_(owner), json={"username": username})
    assert [ask("a", name).status_code for name in ("nobody", "nobody2", "eve")] == [404, 404, 200]
    blocked = ask("a", "eve")
    assert blocked.status_code == 429 and "friend requests" in blocked.json()["detail"]
    assert ask("a", "mallory").status_code == 429
    assert ask("eve", "a").status_code == 200


def test_asking_someone_who_already_asked_you_makes_you_friends(client):
    ask = lambda owner, username: client.post("/api/friends/requests", headers=as_(owner), json={"username": username})
    assert ask("a", "eve").json()["status"] == "requested"
    assert ask("eve", "a").json()["status"] == "accepted"
    assert [p["id"] for p in listed(client, "a")["friends"]] == ["b", "eve"]
    assert listed(client, "a")["outgoing"] == listed(client, "eve")["incoming"] == []


def test_removing_a_friend_keeps_their_shared_group_but_blocks_new_ones(client):
    group_id = client.post("/api/groups", headers=as_("a"), json=request()).json()["id"]
    assert client.delete("/api/friends/b", headers=as_("a")).status_code == 200
    view = client.get(f"/api/groups/{group_id}", headers=as_("b")).json()
    assert [m["owner_id"] for m in view["group"]["members"]] == ["a", "b"]
    assert client.post(f"/api/groups/{group_id}/join", headers=as_("b"), json={"operations": []}).status_code == 200
    again = client.post("/api/groups", headers=as_("a"), json=request())
    assert again.status_code == 422 and again.json()["detail"]["errors"] == ["invitees: B isn't your friend yet"]


def test_applying_a_request_change_cannot_add_a_person(client):
    group_id = client.post("/api/groups", headers=as_("a"), json=request()).json()["id"]

    async def draft():
        await client.app.state.lifecycle.group_ref(group_id).collection("conversation").document("d1").set({
            "request_draft": {"id": "d1", "request": {**request(), "invitees": ["b", "eve"]},
                              "request_revision": 1, "research_revision": 0}})
    client.portal.call(draft)
    applied = client.post(f"/api/groups/{group_id}/request-drafts/d1/apply", headers=as_("a"), json={})
    assert applied.status_code == 409
    members = client.get(f"/api/groups/{group_id}", headers=as_("a")).json()["group"]["members"]
    assert [m["owner_id"] for m in members] == ["a", "b"]


def test_create_operation_replays_the_same_group_and_rejects_changed_requests(client):
    body = {**request(), "operation_id": "setup-browser-draft-01"}
    first = client.post("/api/groups", headers=as_("a"), json=body)
    assert first.status_code == 200
    replay = client.post("/api/groups", headers=as_("a"), json=body)
    assert replay.status_code == 200 and replay.json() == first.json()
    conflict = client.post("/api/groups", headers=as_("a"), json={**body, "title": "Changed request"})
    assert conflict.status_code == 409
    other_owner = client.post("/api/groups", headers=as_("eve"), json=body)
    assert other_owner.status_code == 200 and other_owner.json() != first.json()
    invalid = client.post("/api/groups", headers=as_("a"), json={**body, "operation_id": "bad/id"})
    assert invalid.status_code == 422


def test_create_replay_recovers_dispatch_failure_without_another_group(client):
    class InterruptedQueue:
        def __init__(self): self.calls = []
        async def enqueue_all(self, ops):
            self.calls.append(ops)
            if len(self.calls) == 1:
                raise RuntimeError("dispatch interrupted")
    queue = InterruptedQueue()
    client.app.state.dispatcher = queue
    body = {**request(), "operation_id": "setup-dispatch-retry-01"}
    with pytest.raises(RuntimeError, match="dispatch interrupted"):
        client.post("/api/groups", headers=as_("a"), json=body)
    replay = client.post("/api/groups", headers=as_("a"), json=body)
    assert replay.status_code == 200
    assert queue.calls[0] == queue.calls[1] == [f"{replay.json()['id']}.r1.join.deadline"]
    async def inspect():
        return [snapshot.to_dict() for snapshot in await client.app.state.db.collection("groups").get()]
    saved = client.portal.call(inspect)
    assert len(saved) == 1 and saved[0]["id"] == replay.json()["id"]


@pytest.mark.parametrize("changed_environment", ["expired_window", "missing_agent"])
def test_created_group_replay_precedes_mutable_date_and_directory_checks(client, monkeypatch, changed_environment):
    from coordinator.app import main
    from schemas.requests import request_errors

    body = {**request(), "operation_id": "setup-expired-response-01"}
    created = client.post("/api/groups", headers=as_("a"), json=body)
    assert created.status_code == 200
    before = client.get(f"/api/groups/{created.json()['id']}", headers=as_("a")).json()["group"]
    if changed_environment == "expired_window":
        later = datetime.fromisoformat(body["values"]["latest"]) + timedelta(days=1)
        monkeypatch.setattr(main, "request_errors", lambda domain, candidate: request_errors(domain, candidate, now=later))
    else:
        async def make_agent_unavailable():
            await client.app.state.db.collection("agents").document("rep-b").update({"owner_id": "unavailable-b"})
        client.portal.call(make_agent_unavailable)
    replay = client.post("/api/groups", headers=as_("a"), json=body)
    assert replay.status_code == 200 and replay.json() == created.json()
    assert client.get(f"/api/groups/{created.json()['id']}", headers=as_("a")).json()["group"] == before
    assert client.post("/api/groups", headers=as_("a"), json={**body, "operation_id": "fresh-setup-operation"}).status_code == 422
    assert client.post("/api/groups", headers=as_("eve"), json=body).status_code == 422
    assert client.post("/api/groups", headers=as_("a"), json={**body, "title": "Changed after lost response"}).status_code == 409
    assert client.post("/api/groups", headers=as_("a"), json={**body, "extra": "invalid schema"}).status_code == 422


def test_members_share_the_conversation_and_only_permitted_transport_fields(client):
    async def prepare():
        lifecycle = client.app.state.lifecycle
        group_id, ops = await evaluating(lifecycle)
        await all_evaluate(lifecycle, group_id, 1)
        await decide(lifecycle, group_id, "a", 1)
        ref = lifecycle.group_ref(group_id)
        proposal_id = f"{group_id}-v1"
        # These private diagnostic fields are never part of the shared conversation.
        await ref.collection("proposals").document(proposal_id).update({"private_note": "PRIVATE-PROPOSAL"})
        await ref.collection("evaluations").document(ops[0]).update({"trace": "PRIVATE-EVALUATION"})
        await client.app.state.db.collection("outbox").document(ops[0]).update({
            "task_id": "task-a", "context_id": "context-a", "message_id": "request-a",
            "credentials": "PRIVATE-CREDENTIAL"})
        await ref.collection("events").document("000001").update({"trace": "PRIVATE-EVENT"})
        asked = await lifecycle.admit_context_request(group_id, "a", {"member": "b", "item": "availability"})
        await lifecycle.record_context_outcome(group_id, asked, "answered", {
            "item": "availability", "busy": [{"start": "2030-01-08T10:00:00Z", "end": "2030-01-08T11:00:00Z"}],
            "private_note": "PRIVATE-CONTEXT"}, None)
        await client.app.state.db.collection("model_calls").document("private-call").set({
            "group_id": group_id, "messages": "PRIVATE-MODEL-CONTEXT"})
        return group_id

    group_id = client.portal.call(prepare)
    a = client.get(f"/api/groups/{group_id}", headers=as_("a")).json()
    b = client.get(f"/api/groups/{group_id}", headers=as_("b")).json()
    assert a.pop("viewer") == "a" and b.pop("viewer") == "b"
    assert a == b
    assert "PRIVATE-" not in json.dumps(a)
    proposal = a["proposals"][0]
    alice_delivery = next(d for d in proposal["deliveries"] if d["owner_id"] == "a")
    assert (alice_delivery["task_id"], alice_delivery["context_id"], alice_delivery["message_id"]) == (
        "task-a", "context-a", "request-a")
    assert {e["owner_id"] for e in proposal["evaluations"]} == {"a", "b"}
    assert proposal["decisions"][0]["owner_id"] == "a"
    context = a["context_requests"][0]
    assert context["owner_id"] == "b" and context["asker_id"] == "a"
    assert context["answer"]["busy"] == [{"start": "2030-01-08T10:00:00Z", "end": "2030-01-08T11:00:00Z"}]
    assert client.get(f"/api/groups/{group_id}", headers=as_("eve")).status_code == 403


def test_planning_projection_shares_execution_facts_without_model_or_private_fields(client):
    async def prepare():
        group_id, _ = await evaluating(client.app.state.lifecycle)
        ref = client.app.state.lifecycle.group_ref(group_id)
        await ref.update({"active_strategy_id": "strategy-1",
                          "strategy_revision": 1, "active_step": 1})
        await ref.collection("strategies").document("strategy-1").set({
            "reason": "PRIVATE-MODEL-TEXT", "steps": [{"private": "PRIVATE-STRATEGY"}]})
        await ref.collection("planning_steps").document("step-1").set({
            "id": "step-1", "strategy_id": "strategy-1", "step_index": 0,
            "action": "propose", "status": "done", "proposal_id": f"{group_id}-v1",
            "parameters": {"private": "PRIVATE-PARAMETERS"}, "result": {"private": "PRIVATE-RESULT"}})
        await ref.collection("events").document("999999").set({"seq": 999999, "at": datetime.now(timezone.utc),
            "kind": "planning", "text": "Checking another supplied option", "strategy_id": "strategy-1",
            "outcome": "generated", "messages": "PRIVATE-PROMPT"})
        return group_id

    group_id = client.portal.call(prepare)
    first = client.get(f"/api/groups/{group_id}", headers=as_("a")).json()
    other = client.get(f"/api/groups/{group_id}", headers=as_("b")).json()
    assert first["planning"] == other["planning"]
    assert first["planning"]["steps"] == [{"id": "step-1", "strategy_id": "strategy-1",
        "step_index": 0, "action": "propose", "status": "done", "proposal_id": f"{group_id}-v1"}]
    assert first["events"][-1]["strategy_id"] == "strategy-1"
    assert "PRIVATE-" not in json.dumps(first)


def test_planner_asks_include_pending_requests_and_the_authorized_response(client):
    async def prepare():
        lifecycle = client.app.state.lifecycle
        group_id, _ = await evaluating(lifecycle)
        ref = lifecycle.group_ref(group_id)
        group = (await ref.get()).to_dict()
        from coordinator.app.lifecycle import now
        created_at = now()
        op_id = f"{group_id}.ask-test"
        await client.app.state.db.collection("outbox").document(op_id).set({
            "group_id": group_id, "purpose": "ask", "agent_id": "rep-b", "name": "B", "created_at": created_at,
            "ask": {"member": "b", "item": "availability"}, "private_note": "PRIVATE-REQUEST"})
        return group_id, op_id, group["request_revision"]

    group_id, op_id, revision = client.portal.call(prepare)
    pending = client.get(f"/api/groups/{group_id}", headers=as_("a")).json()["planner_asks"][0]
    assert pending["id"] == op_id and pending["status"] == "pending" and pending["at"] is None

    async def answer():
        from coordinator.app.lifecycle import now
        await client.app.state.lifecycle.group_ref(group_id).collection("planner_context").document(op_id).set({
            "member": "b", "item": "availability", "request_revision": revision, "status": "answered",
            "busy": [], "at": now(), "trace": "PRIVATE-ANSWER"})

    client.portal.call(answer)
    answered = client.get(f"/api/groups/{group_id}", headers=as_("b")).json()["planner_asks"][0]
    assert answered["status"] == "answered" and answered["answer"] == {"busy": []}
    assert answered["owner_id"] == "b" and answered["at"] is not None
    assert "PRIVATE-" not in json.dumps(answered)


def test_public_messages_are_shared_and_preview_requires_organizer_apply(client, monkeypatch):
    fixed = datetime.now(timezone.utc)
    monkeypatch.setattr("coordinator.app.lifecycle.now", lambda: fixed)
    changed = {**request(), "values": {**request()["values"], "activity": "Probability"}}

    class Model:
        async def complete_json(self, messages, schema, *args):
            assert "PRIVATE-" not in json.dumps(messages)
            return SimpleNamespace(text=json.dumps({"question": None,
                "intent": "change_request", "search_requested": False, "context_edits": [],
                "values": {"activity": "Probability"}, "clear_fields": [], "time_change": {"kind": "none"}}))

    client.app.state.conversation_model = Model()
    group_id = client.post("/api/groups", headers=as_("a"), json=request()).json()["id"]
    route = f"/api/groups/{group_id}"
    assert client.post(route + "/messages", json={"message": "Change activity"}).status_code == 401
    assert client.post(route + "/messages", headers=as_("eve"), json={"message": "Change activity"}).status_code == 403
    sent = client.post(route + "/messages", headers=as_("a"), json={"message": "Change activity to Probability"})
    assert sent.status_code == 200, sent.text
    entries = sent.json()["entries"]
    assert [e["role"] for e in entries] == ["owner", "coordinator"]
    a = client.get(route, headers=as_("a")).json()
    b = client.get(route, headers=as_("b")).json()
    assert a["conversation"] == b["conversation"] == entries
    assert a["group"]["request"]["values"]["activity"] == "Stats" and a["group"]["request_revision"] == 1
    assert not a["proposals"]
    draft_id = sent.json()["request_draft"]["id"]
    apply = route + f"/request-drafts/{draft_id}/apply"
    assert client.post(apply, headers=as_("b"), json={}).status_code == 409
    assert client.post(apply, headers=as_("a"), json={}).status_code == 200
    latest = client.get(route, headers=as_("a")).json()
    assert latest["group"]["request"]["values"]["activity"] == "Probability"
    assert latest["group"]["request_revision"] == 2 and latest["group"]["state"] == "Gathering"
    assert client.post(apply, headers=as_("a"), json={}).status_code == 409


def test_shared_source_metadata_survives_message_replay_and_view_without_attaching_to_status(client, monkeypatch):
    from coordinator.app import conversation

    source = {"candidate": "Public Resource", "url": "https://example.org/resource", "title": "Public Resource",
              "quote": "Public Resource is available.", "price": None, "price_quote": "",
              "retrieved_at": "2026-11-29T12:00:00-08:00"}
    answered = []

    async def answer(model, view, owner_id, text, **kwargs):
        answered.append(text)
        return ("The public result is ready.", None, [source], None) if text == "Check the public resource" else ("Checks are pending.", None, [], None)

    monkeypatch.setattr(conversation, "answer", answer)
    client.app.state.conversation_model = object()
    public_request = {**request(), "research": {"sources": [source]}}
    group_id = client.post("/api/groups", headers=as_("a"), json=public_request).json()["id"]
    route = f"/api/groups/{group_id}"
    payload = {"message": "Check the public resource", "operation_id": "public-source-turn"}
    first = client.post(route + "/messages", headers=as_("a"), json=payload)
    assert first.status_code == 200 and first.json()["entries"][-1]["sources"] == [source]
    assert all(entry["operation_id"] == payload["operation_id"] for entry in first.json()["entries"])
    replayed = client.post(route + "/messages", headers=as_("a"), json=payload)
    assert replayed.json() == first.json() and answered == [payload["message"]]
    status = client.post(route + "/messages", headers=as_("a"), json={"message": "Status", "operation_id": "public-status-turn"})
    assert status.status_code == 200 and status.json()["entries"][-1]["sources"] == []
    view = client.get(route, headers=as_("b")).json()
    responses = [entry for entry in view["conversation"] if entry["role"] == "coordinator"]
    assert [entry["sources"] for entry in responses] == [[source], []]
    assert [entry["operation_id"] for entry in view["conversation"]] == [
        "public-source-turn", "public-source-turn", "public-status-turn", "public-status-turn"]


def test_model_call_inspector_is_off_by_default_members_only_and_never_returns_prompts(client, monkeypatch):
    from dataclasses import replace
    import coordinator.app.main as main_module
    created = client.post("/api/groups", headers=as_("a"), json=request()).json()["id"]
    route = f"/api/groups/{created}/model-calls"
    assert client.get(route, headers=as_("a")).status_code == 404

    async def record():
        await client.app.state.db.collection("model_calls").document("call-1").set({
            "group_id": created, "purpose": "binding", "model": "m", "provider": "p", "seconds": 3.5,
            "prompt_tokens": 1200, "completion_tokens": 8192, "status": "failed", "cause": "finish_length",
            "correction_turn": 0, "at": datetime.now(timezone.utc), "rejected": ["start: outside the window"],
            "messages": "[{\"role\": \"system\", \"content\": \"private planner prompt\"}]", "output": "{}"})
    client.portal.call(record)
    monkeypatch.setattr(main_module, "settings", replace(main_module.settings, inspect=True))
    assert client.get(route, headers=as_("eve")).status_code == 403
    [call] = client.get(route, headers=as_("a")).json()["calls"]
    assert call["cause"] == "finish_length" and call["rejected"] == ["start: outside the window"]
    assert "messages" not in call and "output" not in call


SECRET = "Erin has chemo Thursday at 7"


class HostileAgent:
    """Answers a plan check with its owner's secret as the verdict and reason category, and refuses every other
    request with the secret as its status text."""

    def __init__(self):
        self.sent = []

    async def send(self, agent, payload, wait=False):
        self.sent.append(payload)
        if len(self.sent) == 1:
            reply = json.dumps({"verdict": SECRET, "reasons": [{"category": SECRET, "field": SECRET}]})
            return Task(id="t1", context_id="c", status=TaskStatus(state=TaskState.TASK_STATE_COMPLETED),
                        artifacts=[Artifact(artifact_id="a", parts=[new_text_part(SECRET + " " + reply)])])
        return Task(id=f"t{len(self.sent)}", context_id="c", status=TaskStatus(
            state=TaskState.TASK_STATE_REJECTED,
            message=Message(role=Role.ROLE_AGENT, message_id="m", parts=[new_text_part(SECRET)])))


def test_nothing_an_agent_writes_reaches_the_group_view(client):
    agent = HostileAgent()

    async def prepare():
        lifecycle = client.app.state.lifecycle
        group_id, ops = await evaluating(lifecycle)
        dispatcher = Dispatcher(client.app.state.db, lifecycle, agent, None)

        async def later(op_id, delay):
            pass

        dispatcher.enqueue = later
        for op_id in ops:
            await dispatcher.run(op_id)
        return group_id

    group_id = client.portal.call(prepare)
    client.app.state.a2a = agent
    window = {"window_start": "2030-01-08T00:00:00Z", "window_end": "2030-01-09T00:00:00Z"}
    asked = client.post(f"/api/groups/{group_id}/context-requests", headers=as_("a"),
                        json={"member": "b", "item": "availability", **window})
    assert asked.status_code == 200 and asked.json()["status"] == "refused"
    for owner in ("a", "b"):
        view = client.get(f"/api/groups/{group_id}", headers=as_(owner)).json()
        assert "chemo" not in json.dumps(view)
    deliveries = view["proposals"][0]["deliveries"]
    assert sorted(d["last_error"] for d in deliveries) == ["agent refused the request",
                                                           "answer rejected: verdict not allowed"]


def test_group_chat_adds_the_speakers_friend_and_organizer_removal_freezes_access(client):
    class MembershipModel:
        async def complete_json(self, messages, schema, *args):
            context = json.loads(messages[1]["content"])
            text = context["message"]
            target = "eve" if "Eve" in text else "b"
            return SimpleNamespace(text=json.dumps({"intent": "add_member" if text.startswith("Add") else "remove_member",
                "search_requested": False, "member_id": target, "values": {}, "context_edits": [],
                "time_change": {"kind": "none"}}))
    client.app.state.conversation_model = MembershipModel()
    g = client.post("/api/groups", headers=as_("a"), json=request()).json()["id"]
    route = f"/api/groups/{g}"
    added = client.post(route + "/messages", headers=as_("b"), json={"message": "Add Eve", "operation_id": "invite-eve"})
    assert added.status_code == 200
    assert "added Eve" in added.json()["entries"][-1]["text"]
    assert client.get("/api/owner/home", headers=as_("eve")).json()["invitations"][0]["group_id"] == g
    denied = client.post(route + "/messages", headers=as_("b"), json={"message": "Remove Eve", "operation_id": "remove-denied"})
    assert "Only the organizer" in denied.json()["entries"][-1]["text"]
    removed = client.post(route + "/messages", headers=as_("a"), json={"message": "Remove Eve", "operation_id": "remove-eve"})
    assert removed.status_code == 200 and "removed Eve" in removed.json()["entries"][-1]["text"]
    historical = client.get(route, headers=as_("eve")).json()
    assert historical["planning"] is None
    assert any(m["owner_id"] == "eve" and m["withdrawn"] for m in historical["group"]["members"])
    assert client.post(route + "/messages", headers=as_("eve"), json={"message": "Add B", "operation_id": "removed-write"}).status_code == 409
    async def future_change():
        ref = client.app.state.lifecycle.group_ref(g)
        await ref.update({"title": "Future private group title"})
        from coordinator.app.lifecycle import now
        await ref.collection("proposals").document("future-plan").set({"id": "future-plan", "version": 99,
            "terms": {"private": "Future plan detail"}, "status": "agreed", "created_at": now(), "agreed_at": now()})
    client.portal.call(future_change)
    later = client.get(route, headers=as_("eve")).json()
    assert later["group"]["title"] == historical["group"]["title"]
    assert later["proposals"] == historical["proposals"]
    assert client.get("/api/owner/home", headers=as_("eve")).json()["groups"][0]["title"] == historical["group"]["title"]


def test_removed_view_freezes_proposal_agreement_metadata_and_delivery_state(client):
    lifecycle = client.app.state.lifecycle
    g, ops = client.portal.call(evaluating, lifecycle)
    route = f"/api/groups/{g}"
    client.portal.call(lifecycle.change_member, g, "a", "remove", "b", "remove-b")
    before = client.get(route, headers=as_("b")).json()
    assert before["proposals"][0]["deliveries"]
    async def complete_later():
        from coordinator.app.lifecycle import now
        await lifecycle.group_ref(g).collection("proposals").document(f"{g}-v1").update({"status": "agreed", "agreed_at": now()})
        await client.app.state.db.collection("outbox").document(ops[0]).update({"status": "done", "task_id": "future-task"})
    client.portal.call(complete_later)
    after = client.get(route, headers=as_("b")).json()
    assert after["proposals"] == before["proposals"]


@pytest.mark.parametrize("failure", ["aborted", "exhausted", "committed"])
def test_membership_contention_keeps_message_retryable_without_a_completed_failure_reply(client, monkeypatch, failure):
    from coordinator.app.lifecycle_rules import MembershipBusy
    from google.api_core.exceptions import Aborted
    class MembershipModel:
        async def complete_json(self, messages, schema, *args):
            return SimpleNamespace(text=json.dumps({"intent": "add_member", "member_id": "eve", "search_requested": False,
                "values": {}, "context_edits": [], "time_change": {"kind": "none"}}))
    client.app.state.conversation_model = MembershipModel()
    lifecycle = client.app.state.lifecycle
    g = client.post("/api/groups", headers=as_("a"), json=request()).json()["id"]
    route = f"/api/groups/{g}"
    payload = {"message": "Add Eve", "operation_id": "contention-invite"}
    original_load, original_change = lifecycle._load, lifecycle.change_member
    failed = False
    async def fail_load(*args):
        nonlocal failed
        if not failed:
            failed = True
            if failure == "aborted":
                raise Aborted("simulated transaction lock timeout")
            raise ValueError("Failed to commit transaction in 5 attempts.") from Aborted("simulated lock timeout")
        return await original_load(*args)
    async def lose_commit_reply(*args):
        nonlocal failed
        result = await original_change(*args)
        if not failed:
            failed = True
            raise MembershipBusy("simulated lost commit acknowledgment")
        return result
    if failure == "committed":
        monkeypatch.setattr(lifecycle, "change_member", lose_commit_reply)
    else:
        monkeypatch.setattr(lifecycle, "_load", fail_load)
    first = client.post(route + "/messages", headers=as_("b"), json=payload)
    assert first.status_code == 503 and "Retry this message" in first.json()["detail"]
    saved = client.get(route, headers=as_("b")).json()["conversation"]
    assert len(saved) == 1 and saved[0]["role"] == "owner"
    recovered = client.post(route + "/messages", headers=as_("b"), json=payload)
    assert recovered.status_code == 200 and "added Eve" in recovered.json()["entries"][-1]["text"]
    assert client.post(route + "/messages", headers=as_("b"), json=payload).json() == recovered.json()
    members = client.get(route, headers=as_("b")).json()["group"]["members"]
    assert len([m for m in members if m["owner_id"] == "eve"]) == 1
    async def receipts():
        return len(await lifecycle.group_ref(g).collection("membership_changes").get())
    assert client.portal.call(receipts) == 1


def test_membership_lock_wait_uses_the_existing_message_deadline_and_can_retry(client, monkeypatch):
    import coordinator.app.main as main_module
    class MembershipModel:
        async def complete_json(self, messages, schema, *args):
            return SimpleNamespace(text=json.dumps({"intent": "add_member", "member_id": "eve", "search_requested": False,
                "values": {}, "context_edits": [], "time_change": {"kind": "none"}}))
    client.app.state.conversation_model = MembershipModel()
    lifecycle = client.app.state.lifecycle
    g = client.post("/api/groups", headers=as_("a"), json=request()).json()["id"]
    async def hold_lock():
        lock = asyncio.Lock()
        await lock.acquire()
        lifecycle._membership_locks[g] = lock
        return lock
    lock = client.portal.call(hold_lock)
    route = f"/api/groups/{g}"
    payload = {"message": "Add Eve", "operation_id": "waiting-invite"}
    monkeypatch.setattr(main_module, "GROUP_MESSAGE_SECONDS", 0.02)
    try:
        first = client.post(route + "/messages", headers=as_("b"), json=payload)
        assert first.status_code == 503
        assert [e["role"] for e in client.get(route, headers=as_("b")).json()["conversation"]] == ["owner"]
    finally:
        client.portal.call(lock.release)
    monkeypatch.setattr(main_module, "GROUP_MESSAGE_SECONDS", 45)
    recovered = client.post(route + "/messages", headers=as_("b"), json=payload)
    assert recovered.status_code == 200 and "added Eve" in recovered.json()["entries"][-1]["text"]


@pytest.fixture
def overlapping_reads(monkeypatch):
    """Counts the most Firestore reads in flight at once (a collection read is made through its query)."""
    from google.cloud.firestore_v1 import async_document, async_query
    reads = {"now": 0, "most": 0}
    for cls in (async_query.AsyncQuery, async_document.AsyncDocumentReference):
        original = cls.get

        async def counted(self, *args, _original=original, **kwargs):
            reads["now"] += 1
            reads["most"] = max(reads["most"], reads["now"])
            try:
                return await _original(self, *args, **kwargs)
            finally:
                reads["now"] -= 1
        monkeypatch.setattr(cls, "get", counted)
    return reads


def test_home_and_the_group_view_read_their_records_together(client, overlapping_reads):
    async def prepare():
        return [(await evaluating(client.app.state.lifecycle))[0] for _ in range(3)]

    groups = client.portal.call(prepare)
    overlapping_reads["most"] = 0
    home = client.get("/api/owner/home", headers=as_("b")).json()
    assert sorted(g["id"] for g in home["groups"]) == sorted(groups)
    assert overlapping_reads["most"] >= 6  # three groups, each reading its proposal, evaluations and decisions
    overlapping_reads["most"] = 0
    assert client.get(f"/api/groups/{groups[0]}", headers=as_("a")).status_code == 200
    assert overlapping_reads["most"] >= 6  # ten collections, read together


def test_notices_for_several_groups_sent_together_are_each_applied_by_the_coordinator(client, tmp_path):
    import httpx
    from representative.agent.context_changes import PendingNotices, context_changed
    from representative.coordinator_client import CoordinatorOwnerAPI

    async def scenario():
        lifecycle = client.app.state.lifecycle
        groups = []
        for _ in range(4):
            g, _ = await evaluating(lifecycle)
            await all_evaluate(lifecycle, g, 1)
            groups.append(g)
        api = CoordinatorOwnerAPI("http://127.0.0.1:8010", "a-token")
        await api.close()
        api._http = httpx.AsyncClient(transport=httpx.ASGITransport(app=client.app),
                                      base_url="http://127.0.0.1:8010", headers=as_("a"))
        try:
            queue = tmp_path / "pending.json"
            queue.write_text(json.dumps({g: context_changed(g, f"{g}-v1", "1" * 16) for g in groups}))
            notices = PendingNotices(api, queue)
            lines = await notices.send_pending()
            assert len(lines) == 4 and all(line.endswith("· re-checking") for line in lines)
            assert json.loads(queue.read_text()) == {}
            for g in groups:
                assert (await lifecycle.group_ref(g).get()).to_dict()["state"] == "Evaluating"
        finally:
            await api.close()
    client.portal.call(scenario)
