"""The coordinator API answers owners' agents only, by owner bearer credential: directory, create with request
validation, invitations and joining, and member-only group views (Firestore emulator; skipped without
FIRESTORE_EMULATOR_HOST)."""

import hashlib
import os
import uuid
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from google.cloud.firestore import AsyncClient

from coordinator.app.lifecycle import Lifecycle
from coordinator.app.main import app
from coordinator.tests.groups import request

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
        yield

    monkeypatch.setattr(app.router, "lifespan_context", test_store)
    with TestClient(app, base_url="http://127.0.0.1:8010") as http:
        yield http


def as_(owner: str) -> dict:
    return {"Authorization": f"Bearer {owner}-token"}


def test_every_route_needs_an_owner_credential(client):
    for method, path in (("get", "/api/users"), ("get", "/api/owner/home"), ("post", "/api/groups"),
                         ("get", "/api/groups/g"), ("post", "/api/groups/g/close")):
        assert getattr(client, method)(path).status_code == 401, path
    assert client.get("/api/users", headers={"Authorization": "Bearer forged"}).status_code == 401
    assert client.post("/api/session", json={"owner_id": "a", "password": "a"}).status_code in (404, 405)
    assert client.get("/groups/g").status_code == 404  # the coordinator serves no pages


def test_create_validates_the_request_and_invites_platform_users_only(client):
    assert [u["id"] for u in client.get("/api/users", headers=as_("a")).json()["users"]] == ["a", "b", "eve"]
    bad = client.post("/api/groups", headers=as_("a"), json={**request(), "values": {"topic": "Stats"}})
    assert bad.status_code == 422 and "earliest: required" in bad.json()["detail"]["errors"]
    unknown = client.post("/api/groups", headers=as_("a"), json={**request(), "invitees": ["mallory"]})
    assert unknown.status_code == 422 and "no user 'mallory'" in unknown.json()["detail"]["errors"][0]
    alone = client.post("/api/groups", headers=as_("a"), json={**request(), "invitees": ["a"]})
    assert alone.status_code == 422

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
    assert view["viewer"] == "b" and view["group"]["request"]["values"]["topic"] == "Stats"
    assert [(m["owner_id"], m["joined"]) for m in view["group"]["members"]] == [("a", False), ("b", True)]
    assert "agent_id" not in view["group"]["members"][0]
