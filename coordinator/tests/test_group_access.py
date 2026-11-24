"""The group page API answers members only: by owner credential or by a member sign-in session
(Firestore emulator; skipped without FIRESTORE_EMULATOR_HOST)."""

import asyncio
import hashlib
import os
import uuid
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from google.cloud.firestore import AsyncClient

from coordinator.app.auth import SESSION_COOKIE, password_hash
from coordinator.app.lifecycle import Lifecycle
from coordinator.app.main import app

pytestmark = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs the Firestore emulator")


@pytest.fixture
def client(monkeypatch):
    @asynccontextmanager
    async def test_store(app):
        app.state.db = AsyncClient(project=f"test-{uuid.uuid4().hex[:8]}")
        app.state.lifecycle = Lifecycle(app.state.db)
        await seed(app.state.db)
        yield

    monkeypatch.setattr(app.router, "lifespan_context", test_store)
    with TestClient(app, base_url="http://127.0.0.1:8010") as http:
        yield http


async def seed(db: AsyncClient):
    for owner in ("alice", "bob", "eve"):
        salt = uuid.uuid4().hex
        await db.collection("owners").document(owner).set({
            "name": owner.title(), "token_hash": hashlib.sha256(f"{owner}-token".encode()).hexdigest(),
            "password_salt": salt, "password_hash": password_hash(f"{owner}-password", salt)})
    await db.collection("groups").document("g").set({
        "id": "g", "title": "T", "purpose": "P", "state": "Draft", "members": [
            {"owner_id": o, "agent_id": f"rep-{o}", "name": o.title(), "role": "participant", "required": True}
            for o in ("alice", "bob")], "member_owner_ids": ["alice", "bob"], "limits": {}})


def test_group_page_api_needs_a_member_credential(client):
    assert client.get("/api/groups/g").status_code == 401
    assert client.get("/api/groups").status_code == 401
    assert client.post("/api/session", json={"owner_id": "alice", "password": "bob-password"}).status_code == 401
    assert SESSION_COOKIE not in client.cookies

    assert client.post("/api/session", json={"owner_id": "eve", "password": "eve-password"}).status_code == 200
    assert client.get("/api/groups/g").status_code == 403  # signed in, but not a member
    assert client.get("/api/groups").json()["groups"] == []

    client.cookies.clear()
    assert client.post("/api/session", json={"owner_id": "alice", "password": "alice-password"}).status_code == 200
    view = client.get("/api/groups/g")
    assert view.status_code == 200 and view.json()["viewer"] == "Alice"
    assert [g["id"] for g in client.get("/api/groups").json()["groups"]] == ["g"]

    client.cookies.clear()
    assert client.get("/api/groups/g", headers={"Authorization": "Bearer bob-token"}).status_code == 200
    assert client.get("/api/groups/g", headers={"Authorization": "Bearer eve-token"}).status_code == 403
    client.cookies.set(SESSION_COOKIE, "forged")
    assert client.get("/api/groups/g").status_code == 401


FIELDS = [{"name": "fee", "label": "Fee", "unit": "usd", "type": "number", "description": "fee"}]


async def awaiting_bob(db: AsyncClient):
    group = db.collection("groups").document("g")
    await group.update({"state": "AwaitingOwners", "proposal_fields": FIELDS, "current_proposal_id": "g-v2",
                        "current_version": 2, "rechecking": False})
    await group.collection("proposals").document("g-v1").set(
        {"id": "g-v1", "version": 1, "terms": {"fee": 30}, "terms_digest": "1" * 64, "predecessor_id": None})
    await group.collection("proposals").document("g-v2").set(
        {"id": "g-v2", "version": 2, "terms": {"fee": 0}, "terms_digest": "2" * 64, "predecessor_id": "g-v1"})
    await group.collection("evaluations").document("g-v2.evaluate.rep-bob").set(
        {"message_id": "m", "agent_id": "rep-bob", "proposal_id": "g-v2", "purpose": "evaluate", "verdict": "acceptable",
         "reasons": [], "received_at": None, "late": False, "a2a_task_id": "t", "context_revision": "0" * 16})


def test_pages_get_field_labels_and_the_previous_terms(client):
    asyncio.run(awaiting_bob(AsyncClient(project=client.app.state.db.project)))
    bob = {"Authorization": "Bearer bob-token"}
    assert client.get("/api/groups/g", headers=bob).json()["group"]["proposal_fields"] == FIELDS
    pending = client.get("/api/owner/pending", headers=bob).json()
    [item] = pending["pending"]
    assert (item["fields"], item["terms"], item["previous_terms"]) == (FIELDS, {"fee": 0}, {"fee": 30})
    assert pending["groups"]["g"]["title"] == "T" and pending["groups"]["g"]["fields"] == FIELDS


def test_group_page_actions_take_a_member_session_from_this_site_only(client):
    assert client.post("/api/groups/g/start").status_code == 401
    client.post("/api/session", json={"owner_id": "alice", "password": "alice-password"})
    evil = client.post("/api/groups/g/start", headers={"Origin": "http://evil.example"})
    assert evil.status_code == 403
    same_site = client.post("/api/groups/g/start", headers={"Origin": "http://127.0.0.1:8010"})
    assert same_site.status_code == 409 and "organizer" in same_site.json()["detail"]  # authenticated as Alice
