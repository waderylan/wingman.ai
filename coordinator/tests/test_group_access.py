"""The group page API answers members only: by owner credential or by a member sign-in session
(Firestore emulator; skipped without FIRESTORE_EMULATOR_HOST)."""

import hashlib
import os
import uuid
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from google.cloud.firestore import AsyncClient

from coordinator.app.auth import SESSION_COOKIE, password_hash
from coordinator.app.main import app

pytestmark = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs the Firestore emulator")


@pytest.fixture
def client(monkeypatch):
    @asynccontextmanager
    async def test_store(app):
        app.state.db = AsyncClient(project=f"test-{uuid.uuid4().hex[:8]}")
        await seed(app.state.db)
        yield

    monkeypatch.setattr(app.router, "lifespan_context", test_store)
    with TestClient(app, base_url="http://127.0.0.1:8000") as http:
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
