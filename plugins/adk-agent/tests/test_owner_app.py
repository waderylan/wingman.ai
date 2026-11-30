"""The plug-in owner sees the shared conversation through authenticated owner-API calls."""

import copy
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import owner_app


class Coordinator:
    def __init__(self):
        self.calls = []
        self.view = {"viewer": "dave", "group": {"id": "g", "current_proposal_id": "g-v1"},
                     "proposals": [{"id": "g-v1", "terms": {"topic": "Statistics"}}],
                     "events": [{"seq": 1, "text": "Alice created the group"}],
                     "planner_asks": [], "context_requests": []}
        self.pending = [{"group_id": "g", "proposal_id": "g-v1", "proposal_version": 1,
                         "terms_digest": "a" * 64, "evaluation_id": "dave-evaluation"}]

    async def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path == "/api/owner/home":
            return {"groups": [], "pending": copy.deepcopy(self.pending), "reopen": [], "invitations": []}
        if path == "/api/groups/g" and method == "GET":
            return copy.deepcopy(self.view)
        if path == "/api/groups/outsider":
            raise HTTPException(403, "only members of this group can view it")
        return {"recorded": True}


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    dist = tmp_path / "web"
    dist.mkdir()
    (dist / "participant.html").write_text('<div id="root"></div><script src="/assets/participant.js"></script>')
    (dist / "assets").mkdir()
    (dist / "assets" / "participant.js").write_text("/* shared conversation */")
    monkeypatch.setattr(owner_app, "WEB_DIST", dist)
    coordinator = Coordinator()
    app = owner_app.build_owner_app("Dave", "dave", "http://dave.localhost:9204",
        {"owner_password": "dave", "session_secret": "test-secret"}, coordinator, "America/New_York")
    with TestClient(app, base_url="http://dave.localhost:9204") as client:
        yield client, coordinator


def sign_in(client):
    response = client.post("/api/session", json={"password": "dave"})
    assert response.status_code == 200
    assert "httponly" in response.headers["set-cookie"].lower()
    assert "samesite=strict" in response.headers["set-cookie"].lower()
    assert "domain=" not in response.headers["set-cookie"].lower()
    return {"X-CSRF-Token": client.get("/api/me").json()["csrf"]}


def test_group_page_uses_shared_assets_but_data_requires_sign_in(app_client):
    client, coordinator = app_client
    assert client.get("/").text == client.get("/groups/g").text
    assert "participant.js" in client.get("/groups/g").text
    assert client.get("/assets/participant.js").text == "/* shared conversation */"
    for path in ("/api/me", "/api/home", "/api/groups/g"):
        assert client.get(path).status_code == 401
    assert coordinator.calls == []
    sign_in(client)
    me = client.get("/api/me").json()
    assert (me["id"], me["name"], me["timezone"]) == ("dave", "Dave", "America/New_York")
    view = client.get("/api/groups/g").json()
    assert view == {**coordinator.view, "my_decision": {"waiting": True}}
    coordinator.pending[0]["proposal_id"] = "g-v0"
    assert client.get("/api/groups/g").json()["my_decision"] == {"waiting": False}
    assert client.get("/api/groups/outsider").status_code == 403


def test_mutations_require_csrf_and_approval_uses_the_exact_pending_terms(app_client):
    client, coordinator = app_client
    body = {"group_id": "g", "proposal_id": "g-v1", "decision": "approve"}
    assert client.post("/api/decide", json=body).status_code == 401
    headers = sign_in(client)
    coordinator.calls.clear()
    for path, payload in (("/api/decide", body), ("/api/groups/g/resume", {}),
                          ("/api/reopen", {"group_id": "g", "reopen": True})):
        assert client.post(path, json=payload).status_code == 403
    assert client.delete("/api/session").status_code == 403
    assert coordinator.calls == []
    assert client.post("/api/decide", json={**body, "proposal_id": "g-v0"}, headers=headers).status_code == 409
    assert client.post("/api/decide", json=body, headers=headers).status_code == 200
    assert coordinator.calls[-1] == ("POST", "/api/groups/g/decisions", {
        "proposal_id": "g-v1", "proposal_version": 1, "terms_digest": "a" * 64,
        "evaluation_id": "dave-evaluation", "decision": "approve", "operation_id": "g-v1:dave"})
    declined = {**body, "decision": "reject", "reason": "day"}
    assert client.post("/api/decide", json=declined, headers=headers).status_code == 200
    assert coordinator.calls[-1][2]["decision"] == "reject" and coordinator.calls[-1][2]["reason"] == "day"
    assert client.post("/api/groups/g/resume", headers=headers).status_code == 200
    assert coordinator.calls[-1] == ("POST", "/api/groups/g/resume", None)
    assert client.delete("/api/session", headers=headers).status_code == 200
    assert client.get("/api/groups/g").status_code == 401
