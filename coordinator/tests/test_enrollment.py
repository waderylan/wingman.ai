"""Enrollment: only the holder of the enrollment credential adds or removes an owner; a new owner id is created
once with an endpoint that passes the pinning rules, and its owner credential then works (Firestore emulator;
the endpoint tests are skipped without FIRESTORE_EMULATOR_HOST)."""

import dataclasses
import hashlib
import os
import uuid
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from google.cloud.firestore import AsyncClient

import coordinator.app.main as main_module
from schemas.agent_urls import agent_url_error
from coordinator.app.main import app

emulator = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs the Firestore emulator")
ENROLLMENT = {"Authorization": "Bearer enrollment-secret"}
OWNER_TOKEN = "dana-owner-token"
BODY = {"owner_id": "dana", "name": "Dana", "simulated": False, "owner_token_hash": hashlib.sha256(OWNER_TOKEN.encode()).hexdigest(),
        "a2a_url": "https://reps.example.com/a2a/dana", "coordinator_token": "coordinator-token-for-dana"}


@pytest.fixture
def client(monkeypatch):
    @asynccontextmanager
    async def test_store(app):
        app.state.db = AsyncClient(project=f"test-{uuid.uuid4().hex[:8]}")
        yield

    monkeypatch.setattr(app.router, "lifespan_context", test_store)
    monkeypatch.setattr(main_module, "settings",
                        dataclasses.replace(main_module.settings, enrollment_token="enrollment-secret", allow_local_agent_urls=False))
    with TestClient(app, base_url="http://127.0.0.1:8010") as http:
        yield http


def stored(client, collection: str, doc_id: str) -> dict | None:
    snap = client.portal.call(client.app.state.db.collection(collection).document(doc_id).get)
    return snap.to_dict() if snap.exists else None


@pytest.mark.parametrize("url", ["https://reps.example.com/a2a/dana", "https://8.8.8.8:9100/a2a/dana",
                                 "https://0x8.8.8.8/a2a/dana", "https://[2001:4860:4860::8888]/a2a/dana"])
def test_a_public_https_endpoint_is_accepted(url):
    assert agent_url_error(url, allow_local=False) is None


@pytest.mark.parametrize("url", [
    "http://reps.example.com/a2a/dana", "https://localhost/a2a/dana", "https://metadata.google.internal/a2a/dana",
    "https://printer.local/a2a/dana", "https://169.254.169.254/a2a/dana", "https://10.0.0.5/a2a/dana",
    "https://127.0.0.1/a2a/dana", "https://[::1]/a2a/dana", "https://2130706433/a2a/dana", "https://127.1/a2a/dana",
    "https://0x7f000001/a2a/dana", "https://127.0.0.0x1/a2a/dana", "https://0177.0.0.1/a2a/dana",
    "https://0x7f.1/a2a/dana", "https://127.0.0.1./a2a/dana", "https://localhost./a2a/dana", "https://api.localhost/a2a/dana",
    "https://metadata.google.internal./a2a/dana", "https://[::ffff:127.0.0.1]/a2a/dana", "https://[fd00::1]/a2a/dana",
    "https://010.0.0.1/a2a/dana", "https://0/a2a/dana", "https://1.2.3.4.5/a2a/dana",
    "https://user@reps.example.com/a2a/dana", "https://reps.example.com/a2a/dana?x=1", "https://reps.example.com/a2a/../x",
    "ftp://reps.example.com/a2a/dana", "not a url"])
def test_an_unpinnable_endpoint_is_refused(url):
    assert agent_url_error(url, allow_local=False)


def test_local_development_must_opt_in_to_local_endpoints():
    assert agent_url_error("http://127.0.0.1:9100/a2a/dana", allow_local=False)
    assert agent_url_error("http://127.0.0.1:9100/a2a/dana", allow_local=True) is None
    assert agent_url_error("http://user@127.0.0.1:9100/a2a/dana", allow_local=True)


@emulator
def test_only_the_enrollment_credential_enrolls(client):
    assert client.post("/api/enrollments", json=BODY).status_code == 401
    assert client.post("/api/enrollments", json=BODY, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/api/enrollments", json=BODY, headers={"Authorization": f"Bearer {OWNER_TOKEN}"}).status_code == 401
    assert stored(client, "owners", "dana") is None


@emulator
def test_enrollment_is_off_when_no_credential_is_configured(client, monkeypatch):
    monkeypatch.setattr(main_module, "settings", dataclasses.replace(main_module.settings, enrollment_token=""))
    assert client.post("/api/enrollments", json=BODY, headers=ENROLLMENT).status_code == 503
    assert stored(client, "owners", "dana") is None


@emulator
def test_an_enrolled_owner_can_use_its_owner_credential(client):
    assert client.get("/api/friends", headers={"Authorization": f"Bearer {OWNER_TOKEN}"}).status_code == 401
    response = client.post("/api/enrollments", json=BODY, headers=ENROLLMENT)
    assert response.status_code == 201
    assert client.get("/api/friends", headers={"Authorization": f"Bearer {OWNER_TOKEN}"}).json() == {
        "friends": [], "incoming": [], "outgoing": []}
    assert stored(client, "owners", "dana") == {"name": "Dana", "token_hash": BODY["owner_token_hash"], "simulated": False}
    assert stored(client, "agents", "rep-dana") == {"owner_id": "dana", "a2a_url": BODY["a2a_url"],
                                                   "coordinator_token": BODY["coordinator_token"]}


@emulator
def test_an_existing_owner_id_is_refused_and_left_alone(client):
    assert client.post("/api/enrollments", json=BODY, headers=ENROLLMENT).status_code == 201
    other = {**BODY, "name": "Impostor", "owner_token_hash": hashlib.sha256(b"other").hexdigest()}
    assert client.post("/api/enrollments", json=other, headers=ENROLLMENT).status_code == 409
    assert stored(client, "owners", "dana")["name"] == "Dana"


@emulator
def test_a_refused_endpoint_creates_nothing(client):
    response = client.post("/api/enrollments", json={**BODY, "a2a_url": "https://169.254.169.254/a2a/dana"}, headers=ENROLLMENT)
    assert response.status_code == 422
    assert stored(client, "owners", "dana") is None and stored(client, "agents", "rep-dana") is None


@emulator
def test_removing_an_enrollment_needs_the_credential_and_refuses_an_owner_in_a_group(client):
    client.post("/api/enrollments", json=BODY, headers=ENROLLMENT)
    assert client.delete("/api/enrollments/dana").status_code == 401
    assert client.delete("/api/enrollments/dana", headers={"Authorization": f"Bearer {OWNER_TOKEN}"}).status_code == 401
    assert client.delete("/api/enrollments/nobody", headers=ENROLLMENT).status_code == 404

    group = client.app.state.db.collection("groups").document("g1")
    client.portal.call(group.set, {"member_owner_ids": ["dana", "bob"]})
    assert client.delete("/api/enrollments/dana", headers=ENROLLMENT).status_code == 409
    assert stored(client, "owners", "dana") is not None
    client.portal.call(group.delete)

    assert client.delete("/api/enrollments/dana", headers=ENROLLMENT).status_code == 200
    assert stored(client, "owners", "dana") is None and stored(client, "agents", "rep-dana") is None
    assert client.get("/api/friends", headers={"Authorization": f"Bearer {OWNER_TOKEN}"}).status_code == 401


@emulator
def test_replacing_an_agent_needs_the_credential_a_valid_url_and_a_known_owner(client):
    new = {"a2a_url": "https://moved.example.com/a2a/dana", "coordinator_token": "another-coordinator-token"}
    client.post("/api/enrollments", json=BODY, headers=ENROLLMENT)
    assert client.put("/api/enrollments/dana/agent", json=new).status_code == 401
    assert client.put("/api/enrollments/dana/agent", json=new, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.put("/api/enrollments/dana/agent", json={**new, "a2a_url": "https://10.0.0.5/a2a"},
                      headers=ENROLLMENT).status_code == 422
    assert client.put("/api/enrollments/nobody/agent", json=new, headers=ENROLLMENT).status_code == 404
    assert stored(client, "agents", "rep-dana")["a2a_url"] == BODY["a2a_url"]

    response = client.put("/api/enrollments/dana/agent", json=new, headers=ENROLLMENT)
    assert (response.status_code, response.json()) == (200, {"owner_id": "dana"})
    assert stored(client, "agents", "rep-dana") == {"owner_id": "dana", **new}


@emulator
def test_replacing_an_agent_finds_the_record_by_owner_not_by_id(client):
    client.post("/api/enrollments", json=BODY, headers=ENROLLMENT)
    record = stored(client, "agents", "rep-dana")
    client.portal.call(client.app.state.db.collection("agents").document("rep-dana").delete)
    client.portal.call(client.app.state.db.collection("agents").document("adk-agent-dana").set, record)
    new = {"a2a_url": "https://moved.example.com/a2a/dana", "coordinator_token": "another-coordinator-token"}
    assert client.put("/api/enrollments/dana/agent", json=new, headers=ENROLLMENT).status_code == 200
    assert stored(client, "agents", "adk-agent-dana")["a2a_url"] == new["a2a_url"]
    assert stored(client, "agents", "rep-dana") is None
