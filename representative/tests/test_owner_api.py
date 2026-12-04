"""The owner's app API behind the host app: one session per signed-in owner that reaches only that owner's app,
CSRF on every change, direct edits on the same write path as chat (they notify affected groups), must-haves
held for confirmation, and auto-join with the owner's default sharing. No servers or models run."""

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from representative.accounts import Accounts
from representative.agent.membership import Membership
from representative.agent.owner_writes import OwnerWrites
from representative.chat.api import build_owner_app
from representative.chat.hosted_routes import Hosted
from representative.chat.host import SIGN_INS_PER_USERNAME, build_host
from representative.chat.sessions import Sessions
from representative.disclosure.probing import RequestLedger
from representative.tools import preferences
from representative.tools.nextcloud import Stale

ROOT = Path(__file__).resolve().parents[2]
URL = "http://localhost:9200"
SESSIONS = Sessions(b"test-session-secret")
DOMAINS = {p.stem: json.loads(p.read_text()) for p in (ROOT / "domains").glob("*.json")}


class Coordinator:
    def __init__(self):
        self.joined = []

    async def home(self):
        invitations = [] if self.joined else [{"group_id": "g1", "title": "Review", "domain": "plan",
                                               "fields": ["activity", "cost_per_person_usd"]}]
        return {"groups": [], "pending": [], "reopen": [], "invitations": invitations}

    async def friends(self):
        return {"friends": [], "incoming": [], "outgoing": []}

    async def join(self, group_id, operations):
        self.joined.append((group_id, operations))

    async def decide(self, *args):
        raise AssertionError("no decision in these tests")


def test_background_runtime_handles_departure_tombstones_and_retains_cursor_after_failed_join_or_read(tmp_path):
    from representative.runtime import sync_groups

    class Changes:
        def __init__(self):
            self.cursors = []
            self.fail_read = True

        async def sync(self, since):
            self.cursors.append(since)
            return {"groups": [{"id": "left", "left": True},
                               {"id": "g1", "state": "Agreed", "current_proposal_id": "v1", "title": "Lunch"}],
                    "invitations": [{"group_id": "invite", "title": "Dinner", "domain": "plan", "fields": []}],
                    "cursor": "new"}

        async def group(self, group_id):
            assert group_id == "g1"
            if self.fail_read:
                self.fail_read = False
                raise RuntimeError("unavailable")
            return {"group": {"id": group_id}}

    class Joining:
        def __init__(self):
            self.fail = True
            self.applied = []

        async def sync(self, changes):
            if self.fail:
                self.fail = False
                raise RuntimeError("join not acknowledged")
            self.applied.append(changes)

    class Commitments:
        def __init__(self):
            self.views = []

        def status(self, group_id):
            return None

        async def reconcile(self, views):
            self.views.append(views)

    async def scenario():
        coordinator, membership, commitments = Changes(), Joining(), Commitments()
        cursor = "old"
        with pytest.raises(RuntimeError, match="join not acknowledged"):
            cursor = await sync_groups(coordinator, membership, commitments, cursor)
        assert cursor == "old"
        cursor = await sync_groups(coordinator, membership, commitments, cursor)
        assert cursor == "old" and commitments.views == [[]]
        cursor = await sync_groups(coordinator, membership, commitments, cursor)
        assert cursor == "new" and commitments.views[-1] == [{"group": {"id": "g1"}}]
        assert coordinator.cursors == ["old", "old", "old"]
        assert all(changes["groups"][0] == {"id": "left", "left": True} for changes in membership.applied)
    asyncio.run(scenario())


class Calendar:
    """One event; an update with an old ETag is refused as Nextcloud would."""

    def __init__(self):
        self.etag = '"1"'

    def update(self, uid, changes, etag=None):
        if etag != self.etag:
            raise Stale("the event changed since it was read")
        self.etag = '"2"'
        return {"uid": uid, "summary": "Dentist", "start": changes["start"].isoformat(),
                "end": changes["end"].isoformat(), "tentative": False}


class Notifier:
    def __init__(self):
        self.calls = 0
        self.requested = 0

    async def context_changed(self):
        self.calls += 1
        return ["Review · re-checking"]

    def request_check(self):
        self.requested += 1


class Notes:
    """One note; an update with an old ETag is refused as Nextcloud would."""

    def __init__(self):
        self.etag = "e1"

    def update(self, note_id, content, etag=None):
        if etag != self.etag:
            raise Stale("the note changed since it was read")
        self.etag = "e2"
        return {"id": note_id, "title": "Food", "content": content, "etag": self.etag}


class NoChat:
    async def resolve(self, thread, choice):
        return {"changes": [await self.writes.resolve(thread, choice)]}


def owner_app_for(persona: str, tmp_path: Path, coordinator=None, notifier=None, intake=None, sessions=SESSIONS,
                  inspector=None, notes=None):
    prefs = tmp_path / f"{persona}-preferences.json"
    prefs.write_text(json.dumps({"revision": 1, "preferences": []}))
    profile = {"id": persona, "name": persona.title(), "timezone": "America/Los_Angeles", "simulated": True}
    writes = OwnerWrites(Calendar(), notes, prefs, DOMAINS, notifier or Notifier(), InMemorySaver())
    chat = NoChat()
    chat.writes = writes
    coordinator = coordinator or Coordinator()
    membership = Membership(coordinator, tmp_path / f"{persona}-grants.json", tmp_path / f"{persona}-sharing.json")
    hosted = Hosted(profile, coordinator, membership, writes, chat, RequestLedger(tmp_path / f"{persona}.sqlite"))
    app = build_owner_app(profile, sessions, coordinator, InMemorySaver(), intake or SimpleNamespace(), membership,
                          DOMAINS, hosted, inspector=inspector)
    return app, prefs


def host_for(tmp_path: Path, owner_apps: dict, accounts: list[str] | None = None) -> TestClient:
    """The host app with accounts (password = username) and running owner apps; the two differ only when a test
    needs an account whose app is not running."""
    store = Accounts(tmp_path / "accounts.sqlite")
    for username in accounts or owner_apps:
        store.add(username, username.title(), "America/Los_Angeles", username)
    runtimes = {persona: SimpleNamespace(owner_app=app) for persona, app in owner_apps.items()}
    host = build_host(store, SESSIONS, runtimes, None, None, None, URL, web_dist=tmp_path / "no-dist")
    return TestClient(host, base_url=URL)


def app_for(persona: str, tmp_path: Path, coordinator=None, notifier=None, intake=None, notes=None):
    app, prefs = owner_app_for(persona, tmp_path, coordinator, notifier, intake, notes=notes)
    return host_for(tmp_path, {persona: app}), prefs


def signed_in(client: TestClient, username: str) -> dict:
    """Signs in with the password equal to the username and returns the session's CSRF header."""
    response = client.post("/api/session", json={"username": username, "password": username})
    assert response.status_code == 200
    assert "domain=" not in response.headers["set-cookie"].lower()  # host-only cookie
    return {"X-CSRF-Token": client.get("/api/me").json()["csrf"]}


def session_cookie(sessions: Sessions, owner_id: str) -> str:
    response = JSONResponse({})
    sessions.start(response, owner_id)
    return response.headers["set-cookie"].split(";")[0].split("=", 1)[1]


@pytest.mark.parametrize("failure", ["store", "network"])
def test_private_status_outage_returns_a_recoverable_error(tmp_path, monkeypatch, failure):
    import httpx
    from representative.agent.loop import ToolInputError

    async def unavailable(self, message, operation_id, web_search=False):
        if failure == "store":
            raise ToolInputError("Current plans are unavailable")
        raise httpx.ConnectError("Current plans are unavailable")

    monkeypatch.setattr(NoChat, "reply", unavailable, raising=False)
    client, _ = app_for("alice", tmp_path)
    response = client.post("/api/chat", headers=signed_in(client, "alice"),
                           json={"message": "Which plans need my decision?", "operation_id": "private-status-retry-01"})
    assert response.status_code == 503 and "Try again" in response.json()["detail"]


def test_group_setup_forwards_the_operation_with_owner_timezone_after_csrf_check(tmp_path):
    class CreationCoordinator(Coordinator):
        def __init__(self):
            super().__init__()
            self.requests = []
        async def create(self, request):
            self.requests.append(request)
            return {"id": "created-group"}
    coordinator = CreationCoordinator()
    client, _ = app_for("alice", tmp_path, coordinator=coordinator)
    headers = signed_in(client, "alice")
    body = {"domain": "plan", "title": "Workshop", "timezone": "UTC", "values": {}, "details": "", "invitees": ["bob"],
            "operation_id": "setup-browser-draft-01"}
    assert client.post("/api/groups", json=body).status_code == 403
    response = client.post("/api/groups", headers=headers, json=body)
    assert response.status_code == 200 and response.json() == {"id": "created-group"}
    assert coordinator.requests == [{**body, "timezone": "America/Los_Angeles"}]


def test_retryable_intake_failure_is_unavailable_and_legitimate_clarification_is_success(tmp_path):
    class Directory(Coordinator):
        async def users(self): return {"users": [{"id": "alice", "name": "Alice"}]}
    class IntakeResult:
        retryable = True
        async def reply(self, *args, **kwargs):
            return {"reply": "That took too long, but your setup is saved. Try again.",
                    "retryable": self.retryable, "ready": False, "action": "continue"}
    intake = IntakeResult()
    client, _ = app_for("alice", tmp_path, coordinator=Directory(), intake=intake)
    headers = signed_in(client, "alice")
    payload = {"message": "Plan something together", "draft_id": "draft001", "operation_id": "retry-intake-01"}
    failed = client.post("/api/intake", headers=headers, json=payload)
    assert failed.status_code == 503 and "setup is saved" in failed.json()["detail"]
    intake.retryable = False
    incomplete = client.post("/api/intake", headers=headers, json=payload)
    assert incomplete.status_code == 200 and not incomplete.json()["ready"]


def test_home_start_uses_owner_session_csrf_and_durable_single_opening(tmp_path):
    from representative.agent.intake import Intake, STARTERS
    from schemas.proposals import domains
    profile = {"id": "alice", "name": "Alice", "timezone": "America/Los_Angeles"}
    intake = Intake(profile, domains(), None, tmp_path / "intake")
    client, _ = app_for("alice", tmp_path, intake=intake)
    body = {"starter": "ideas", "draft_id": "starter0123456789", "operation_id": "start-operation-01"}
    assert client.post("/api/intake/start", json=body).status_code == 401
    headers = signed_in(client, "alice")
    assert client.post("/api/intake/start", json=body).status_code == 403
    first = client.post("/api/intake/start", headers=headers, json=body)
    assert first.status_code == 200
    assert first.json()["entries"][0]["text"] == STARTERS["ideas"]
    assert client.post("/api/intake/start", headers=headers, json=body).json() == first.json()
    assert len(intake.transcript(body["draft_id"])) == 1
    assert client.post("/api/intake/start", headers=headers, json={**body, "starter": "check"}).status_code == 422
    assert client.post("/api/chat/start", headers=headers, json=body).status_code == 422


def test_the_planning_chat_links_to_the_created_group_and_never_reaches_the_coordinator(tmp_path):
    from representative.agent.intake import Intake
    from schemas.proposals import domains

    class CreationCoordinator(Coordinator):
        def __init__(self):
            super().__init__()
            self.requests = []
        async def create(self, request):
            self.requests.append(request)
            return {"id": "created-group"}
        async def group(self, group_id):
            return {"group": {"id": group_id, "members": [{"owner_id": "alice"}], "current_proposal_id": None}}
    profile = {"id": "alice", "name": "Alice", "timezone": "America/Los_Angeles"}
    intake = Intake(profile, domains(), None, tmp_path / "intake")
    intake._append("draft0001", {"role": "intake", "text": "What would you like to plan?", "at": 1.0})
    intake._append("draft0001", {"role": "owner", "text": "Dinner with Bob", "at": 2.0})
    intake._append("draft0001", {"role": "interpretation", "arguments": {"secret": "model output"}})
    intake._append("draft0001", {"role": "intake", "text": "Which day?", "parts": ["Which day?"], "sources": [],
                                 "request": {"title": "Dinner"}, "at": 3.0})
    coordinator = CreationCoordinator()
    client, _ = app_for("alice", tmp_path, coordinator=coordinator, intake=intake)
    assert client.get("/api/groups/created-group/planning-chat").status_code == 401
    headers = signed_in(client, "alice")
    assert client.get("/api/groups/created-group/planning-chat", headers=headers).status_code == 404
    assert client.get("/api/groups/created-group", headers=headers).json()["planning_chat"] is False
    body = {"domain": "plan", "title": "Dinner", "values": {}, "details": "", "invitees": ["bob"],
            "operation_id": "setup-browser-draft-01"}
    for _ in range(2):
        assert client.post("/api/groups", headers=headers, json={**body, "draft_id": "draft0001"}).status_code == 200
    assert all("draft_id" not in request for request in coordinator.requests) and len(coordinator.requests) == 2
    assert json.loads((tmp_path / "intake" / "groups.json").read_text()) == {"created-group": "draft0001"}
    assert client.get("/api/groups/created-group", headers=headers).json()["planning_chat"] is True
    chat = client.get("/api/groups/created-group/planning-chat", headers=headers)
    assert chat.status_code == 200
    assert chat.json() == {"entries": [
        {"role": "intake", "text": "What would you like to plan?", "at": 1.0, "sources": []},
        {"role": "owner", "text": "Dinner with Bob", "at": 2.0, "sources": []},
        {"role": "intake", "text": "Which day?", "at": 3.0, "parts": ["Which day?"], "sources": []}]}

    def broken_disk(group_id, draft_id):
        raise OSError("disk full")
    intake.link_group = broken_disk
    created = client.post("/api/groups", headers=headers, json={**body, "draft_id": "draft0001"})
    assert created.status_code == 200 and created.json() == {"id": "created-group"}


def test_a_planning_chat_needs_a_valid_draft_with_an_owner_message(tmp_path):
    from representative.agent.intake import Intake
    from schemas.proposals import domains
    profile = {"id": "alice", "name": "Alice", "timezone": "America/Los_Angeles"}
    intake = Intake(profile, domains(), None, tmp_path / "intake")
    intake.link_group("bad-draft", "../escape")
    intake.link_group("empty", "draft0002")
    intake._append("draft0002", {"role": "intake", "text": "What would you like to plan?", "at": 1.0})
    assert "bad-draft" not in intake.drafts._links()
    assert not intake.has_planning_chat("bad-draft") and not intake.has_planning_chat("empty")
    assert intake.planning_chat("empty") == []


def test_the_group_search_switch_is_forwarded_with_the_owners_credential(tmp_path):
    class SwitchCoordinator(Coordinator):
        actions = []

        async def action(self, group_id, operation, body=None):
            self.actions.append((group_id, operation, body))
            return {"web_search": body["enabled"], "research_revision": 1}

    coordinator = SwitchCoordinator()
    client, _ = app_for("alice", tmp_path, coordinator=coordinator)
    assert client.post("/api/groups/g1/web-search", json={"enabled": True}).status_code == 401
    csrf = signed_in(client, "alice")
    assert client.post("/api/groups/g1/web-search", headers=csrf, json={"enabled": True}).status_code == 200
    assert coordinator.actions == [("g1", "web-search", {"enabled": True})]


def test_friend_routes_pass_through_with_the_owners_credential_and_show_requests_on_home(tmp_path):
    from fastapi import HTTPException

    class FriendCoordinator(Coordinator):
        def __init__(self):
            super().__init__()
            self.calls = []

        async def friends(self):
            return {"friends": [], "incoming": [{"id": "bob", "name": "Bob"}], "outgoing": []}

        async def request_friend(self, username):
            self.calls.append(("request", username))
            if username == "nobody":
                raise HTTPException(404, "No user named 'nobody'")
            return {"status": "requested", "friend": {"id": username, "name": username.title()}}

        async def accept_friend(self, username):
            self.calls.append(("accept", username))
            return {"friend": {"id": username, "name": username.title()}}

        async def remove_friend(self, username):
            self.calls.append(("remove", username))
            return {"removed": username}

    coordinator = FriendCoordinator()
    client, _ = app_for("alice", tmp_path, coordinator=coordinator)
    assert client.get("/api/friends").status_code == 401
    csrf = signed_in(client, "alice")
    assert client.post("/api/friends/requests", json={"username": "carol"}).status_code == 403
    assert client.delete("/api/friends/bob").status_code == 403
    assert coordinator.calls == []
    assert client.get("/api/friends").json()["incoming"] == [{"id": "bob", "name": "Bob"}]
    assert client.post("/api/friends/requests", headers=csrf, json={"username": " Carol "}).json()["status"] == "requested"
    missing = client.post("/api/friends/requests", headers=csrf, json={"username": "nobody"})
    assert missing.status_code == 404 and missing.json()["detail"] == "No user named 'nobody'"
    assert client.post("/api/friends/bob/accept", headers=csrf).json()["friend"]["name"] == "Bob"
    assert client.delete("/api/friends/bob", headers=csrf).json() == {"removed": "bob"}
    assert coordinator.calls == [("request", "carol"), ("request", "nobody"), ("accept", "bob"), ("remove", "bob")]
    assert client.get("/api/home").json()["friend_requests"] == [{"id": "bob", "name": "Bob"}]


def test_a_session_reaches_only_its_own_owners_app(tmp_path):
    alice_app, _ = owner_app_for("alice", tmp_path)
    bob_app, _ = owner_app_for("bob", tmp_path)
    host = host_for(tmp_path, {"alice": alice_app, "bob": bob_app})
    moved = host.get("/api/me", headers={"Host": "127.0.0.1:9200"}, follow_redirects=False)
    assert moved.status_code == 307 and moved.headers["location"] == f"{URL}/api/me"
    assert host.get("/api/me").status_code == 401
    assert host.post("/api/session", json={"username": "alice", "password": "bob"}).status_code == 401
    assert host.post("/api/session", json={"username": "nobody", "password": "alice"}).status_code == 401
    signed_in(host, "alice")
    assert host.get("/api/me").json()["name"] == "Alice"
    assert host.put("/api/sharing", json={"reasons": True, "availability": False, "limits": []}).status_code == 403

    # Bob's own app refuses Alice's session even if a request reached it.
    alices = {"Cookie": f"owner_session={host.cookies.get('owner_session')}"}
    direct = TestClient(bob_app, base_url=URL)
    assert direct.get("/api/me", headers=alices).status_code == 401
    assert direct.get("/api/rules", headers=alices).status_code == 401
    assert TestClient(alice_app, base_url=URL).get("/api/me", headers=alices).status_code == 200


def test_a_forged_or_orphaned_session_is_refused(tmp_path):
    alice_app, _ = owner_app_for("alice", tmp_path)
    host = host_for(tmp_path, {"alice": alice_app}, accounts=["alice", "carol"])
    for value in (session_cookie(Sessions(b"another-secret"), "alice"),  # signed by someone else
                  session_cookie(SESSIONS, "carol"),  # valid, but Carol's app is not running
                  session_cookie(SESSIONS, "nobody")):  # valid, but no such account
        cookie = {"Cookie": f"owner_session={value}"}
        assert host.get("/api/me", headers=cookie).status_code == 401
    assert host.post("/api/session", json={"username": "carol", "password": "carol"}).status_code == 503


def test_sign_out_clears_the_session_and_needs_its_csrf_token(tmp_path):
    client, _ = app_for("alice", tmp_path)
    csrf = signed_in(client, "alice")
    assert client.delete("/api/session").status_code == 403
    assert client.delete("/api/session", headers=csrf).status_code == 200
    assert client.get("/api/me").status_code == 401


def test_a_direct_calendar_edit_takes_the_same_path_as_chat(tmp_path):
    notifier = Notifier()
    client, _ = app_for("alice", tmp_path, notifier=notifier)
    csrf = signed_in(client, "alice")
    move = {"start": "2030-01-08T15:00", "end": "2030-01-08T16:00", "etag": '"1"'}
    response = client.patch("/api/calendar/dentist", json=move, headers=csrf)
    assert response.status_code == 200 and response.json()["notices"] == ["Review · re-checking"]
    assert response.json()["change"]["record"]["start"] == "2030-01-08T15:00:00-08:00" and notifier.calls == 1
    stale = client.patch("/api/calendar/dentist", json=move, headers=csrf)  # the ETag the owner saw is old
    assert stale.status_code == 412 and notifier.calls == 1


def test_a_direct_series_edit_carries_a_validated_repeat_rule(tmp_path, monkeypatch):
    seen = []

    def update(self, uid, changes, etag=None):
        seen.append(changes)
        return {"uid": uid, "summary": "Yoga", "start": changes["start"].isoformat(), "end": changes["end"].isoformat(),
                "tentative": False}

    monkeypatch.setattr(Calendar, "update", update)
    client, _ = app_for("alice", tmp_path)
    csrf = signed_in(client, "alice")
    times = {"start": "2030-01-08T19:00", "end": "2030-01-08T20:00", "etag": '"1"'}
    assert client.patch("/api/calendar/yoga", json={**times, "repeat": {"days": ["TH", "TU"], "until": "2030-02-01"}},
                        headers=csrf).status_code == 200
    assert client.patch("/api/calendar/yoga", json={**times, "repeat": None}, headers=csrf).status_code == 200
    assert client.patch("/api/calendar/yoga", json=times, headers=csrf).status_code == 200
    assert [c.get("repeat", "unchanged") for c in seen] == [{"days": ["TU", "TH"], "until": "2030-02-01"}, None, "unchanged"]
    bad = client.patch("/api/calendar/yoga", json={**times, "repeat": {"days": ["FUNDAY"]}}, headers=csrf)
    assert bad.status_code == 422 and len(seen) == 3


def test_a_must_have_from_the_rules_view_waits_for_confirm(tmp_path):
    client, prefs = app_for("alice", tmp_path)
    csrf = signed_in(client, "alice")
    rule = {"kind": "hard", "text": "Fee at most $10", "domain": "plan", "scope": "Study sessions", "field": "cost_per_person_usd",
            "op": "<=", "value": 10}
    change = client.post("/api/rules", json={"rule": rule, "revision": 1}, headers=csrf).json()["change"]
    assert change["pending"] and preferences.load(prefs)["revision"] == 1
    assert [p["thread_id"] for p in client.get("/api/home").json()["confirmations"]] == [change["thread_id"]]
    confirmed = client.post(f"/api/confirm/{change['thread_id']}", json={"choice": "confirm"}, headers=csrf)
    assert confirmed.status_code == 200 and preferences.load(prefs)["preferences"][0]["field"] == "cost_per_person_usd"
    wrong = client.post("/api/rules", json={"rule": {**rule, "kind": "soft", "field": "imaginary_cost"}, "revision": 2},
                        headers=csrf)
    assert wrong.json()["change"]["saved"] is False  # a field outside the canonical contract
    assert wrong.status_code == 409


def test_conditional_must_have_keeps_exact_scope_through_confirmation_and_readback(tmp_path):
    client, prefs = app_for("alice", tmp_path)
    csrf = signed_in(client, "alice")
    rule = {"id": "pool-budget", "kind": "hard", "text": "Never spend over $25 per person when playing pool",
            "scope": "Playing pool after work", "domain": "plan", "field": "cost_per_person_usd",
            "op": "<=", "value": 25, "unit": "usd"}
    response = client.post("/api/rules", json={"rule": rule, "revision": 1}, headers=csrf)
    assert response.status_code == 200
    pending = response.json()["change"]
    assert pending["pending"] and not pending["saved"]
    assert preferences.load(prefs) == {"revision": 1, "preferences": []}
    [confirmation] = client.get("/api/home").json()["confirmations"]
    expected = {**rule, "source": "explicit"}
    assert confirmation["preference"] == expected
    assert confirmation["thread_id"] == pending["thread_id"]

    confirmed = client.post(f"/api/confirm/{pending['thread_id']}", json={"choice": "confirm"}, headers=csrf)
    assert confirmed.status_code == 200
    assert confirmed.json()["changes"][0]["record"]["scope"] == rule["scope"]
    stored = preferences.load(prefs)
    assert stored == {"revision": 2, "preferences": [expected]}
    assert client.get("/api/rules").json()["preferences"] == [expected]
    assert client.get("/api/home").json()["confirmations"] == []


@pytest.mark.parametrize("extra", [{"scpoe": "Playing pool"}, {"scope": None}])
def test_rules_api_rejects_unknown_fields_and_invalid_scope_without_preparing_a_change(tmp_path, extra):
    client, prefs = app_for("alice", tmp_path)
    csrf = signed_in(client, "alice")
    rule = {"kind": "hard", "text": "Never spend over $25", "scope": "Playing pool",
            "field": "cost_per_person_usd", "op": "<=", "value": 25, **extra}
    response = client.post("/api/rules", json={"rule": rule, "revision": 1}, headers=csrf)
    assert response.status_code == 422
    assert preferences.load(prefs) == {"revision": 1, "preferences": []}
    assert client.get("/api/home").json()["confirmations"] == []


def test_sign_in_attempts_are_limited_per_username(tmp_path):
    alice_app, _ = owner_app_for("alice", tmp_path)
    bob_app, _ = owner_app_for("bob", tmp_path)
    host = host_for(tmp_path, {"alice": alice_app, "bob": bob_app})
    for _ in range(SIGN_INS_PER_USERNAME):
        assert host.post("/api/session", json={"username": "alice", "password": "wrong"}).status_code == 401
    limited = host.post("/api/session", json={"username": "alice", "password": "alice"})
    assert limited.status_code == 429 and limited.headers["Retry-After"] == "60"
    signed_in(host, "bob")


def test_overlapping_syncs_join_once_and_a_refused_share_preserves_the_grant(tmp_path):
    from fastapi import HTTPException

    async def scenario():
        coordinator = Coordinator()
        membership = Membership(coordinator, tmp_path / "grants.json", tmp_path / "sharing.json")
        home = await coordinator.home()
        await asyncio.gather(membership.sync(home), membership.sync(home))
        assert len(coordinator.joined) == 1
        before = membership.grants_path.read_bytes()

        async def refuse(*args):
            raise HTTPException(409, "refused")

        coordinator.join = refuse
        with pytest.raises(HTTPException):
            await membership.share("g1", ["verdict", "limit:cost_per_person_usd"])
        assert membership.grants_path.read_bytes() == before
        with pytest.raises(HTTPException):
            await membership.sync({"invitations": [{"group_id": "g2", "domain": "plan", "fields": []}]})
        assert membership.grants_path.read_bytes() == before

    asyncio.run(scenario())


def test_a_join_committed_before_a_lost_reply_is_retried_after_restart(tmp_path):
    import httpx

    async def scenario():
        coordinator = Coordinator()
        grants = tmp_path / "grants.json"
        membership = Membership(coordinator, grants, tmp_path / "sharing.json")
        home = await coordinator.home()
        original = coordinator.join

        async def lose_reply(group_id, operations):
            pending = json.loads(grants.read_text())[group_id]
            assert pending["revoked"] and pending["pending_operations"] == operations
            await original(group_id, operations)
            raise httpx.ReadError("lost reply after commit")

        coordinator.join = lose_reply
        with pytest.raises(httpx.ReadError):
            await membership.sync(home)
        assert (await coordinator.home())["invitations"] == []
        coordinator.join = original
        restarted = Membership(coordinator, grants, tmp_path / "sharing.json")
        assert await restarted.sync(await coordinator.home()) == ["g1"]
        grant = json.loads(grants.read_text())["g1"]
        assert grant["revision"] == 1 and not grant["revoked"] and "pending_operations" not in grant

    asyncio.run(scenario())


def test_closed_group_cancels_pending_join_and_stale_invitations_but_retries_withdrawal(tmp_path):
    async def scenario():
        coordinator = Coordinator()
        grants = tmp_path / "grants.json"
        grants.write_text(json.dumps({
            "g1": {"revision": 0, "operations": [], "revoked": True, "domain": "plan", "pending_operations": ["verdict"]},
            "g2": {"revision": 1, "operations": [], "revoked": True, "withdrawn": True, "pending_withdraw": True}}))
        membership = Membership(coordinator, grants, tmp_path / "sharing.json")
        withdrawn = []
        async def action(group_id, name):
            withdrawn.append((group_id, name))
        coordinator.action = action
        home = {"groups": [{"id": "g1", "state": "Closed"}, {"id": "g2", "state": "Closed"}],
                "invitations": [{"group_id": "g1", "fields": [], "domain": "plan"}]}
        assert await membership.sync(home) == []
        assert coordinator.joined == [] and withdrawn == [("g2", "withdraw")]
        saved = json.loads(grants.read_text())
        assert "pending_operations" not in saved["g1"] and "pending_withdraw" not in saved["g2"]
    asyncio.run(scenario())


def test_invitations_are_joined_with_the_default_sharing(tmp_path):
    coordinator = Coordinator()
    client, _ = app_for("carol", tmp_path, coordinator=coordinator)
    csrf = signed_in(client, "carol")
    client.put("/api/sharing", json={"reasons": True, "availability": False, "limits": ["cost_per_person_usd"]},
               headers=csrf)
    client.get("/api/home")
    assert coordinator.joined == [("g1", ["verdict", "reason_categories", "limit:cost_per_person_usd"])]
    grant = json.loads((tmp_path / "carol-grants.json").read_text())["g1"]
    assert (grant["revision"], grant["domain"], grant["revoked"]) == (1, "plan", False)
    asyncio.run(Membership(coordinator, tmp_path / "carol-grants.json", tmp_path / "s.json").share("g1", ["verdict"]))
    assert json.loads((tmp_path / "carol-grants.json").read_text())["g1"]["revision"] == 2
    with pytest.raises(KeyError):
        asyncio.run(Membership(coordinator, tmp_path / "carol-grants.json", tmp_path / "s.json").share("g2", []))


def test_editing_a_group_after_unfriending_a_member_keeps_that_member_valid_and_named(tmp_path, monkeypatch):
    from representative.agent import intake as intake_module
    from representative.agent.intake import Intake
    from representative.tests.test_intake import DOMAINS as INTAKE_DOMAINS, Model, NOW

    monkeypatch.setattr(intake_module, "current_time", lambda zone: NOW.astimezone(zone))
    members = [{"owner_id": "alice", "name": "Alice", "role": "organizer"}, {"owner_id": "bob", "name": "Bob", "role": "member"},
               {"owner_id": "carol", "name": "Carol", "role": "member"}]
    request = {"title": "Dinner", "timezone": "America/Los_Angeles", "details": "Catch up", "values": {
        "activity": "Dinner", "options": [{"value": "Luna", "price": None}], "earliest": "2026-11-27T18:00:00-08:00",
        "latest": "2026-11-27T21:00:00-08:00", "duration_minutes": 60}}

    class OnlyBobIsAFriend(Coordinator):
        async def users(self): return {"users": [{"id": "bob", "name": "Bob"}]}
        async def group(self, group_id):
            return {"group": {"id": group_id, "domain": "plan", "state": "Planning", "request_revision": 1, "current_version": 1,
                              "request": request, "members": members}}

    profile = {"id": "alice", "name": "Alice", "timezone": "America/Los_Angeles"}
    intake = Intake(profile, INTAKE_DOMAINS, Model({"values": {"duration_minutes": 90}}), tmp_path / "intake")
    client, _ = app_for("alice", tmp_path, coordinator=OnlyBobIsAFriend(), intake=intake)
    headers = signed_in(client, "alice")
    draft = client.get("/api/groups/dinner-1/intake").json()
    assert draft["people"] == [{"id": "bob", "name": "Bob"}, {"id": "carol", "name": "Carol"}]
    reply = client.post("/api/groups/dinner-1/intake", headers=headers, json={
        "message": "Make it 90 minutes", "draft_id": draft["draft_id"], "request": draft["request"]})
    assert reply.status_code == 200, reply.text
    assert reply.json()["request"]["values"]["duration_minutes"] == 90
    assert "Carol" in reply.json()["reply"]


def test_a_cookie_with_non_ascii_text_is_refused_and_a_copied_cookie_dies_at_sign_out(tmp_path):
    accounts = Accounts(tmp_path / "accounts.sqlite")
    accounts.add("alice", "Alice", "America/Los_Angeles", "alice")
    sessions = Sessions(b"test-session-secret", accounts.session_generation)
    app, _ = owner_app_for("alice", tmp_path, sessions=sessions)
    host = build_host(accounts, sessions, {"alice": SimpleNamespace(owner_app=app)}, None, None, None, URL, web_dist=tmp_path / "no-dist")
    client = TestClient(host, base_url=URL)
    csrf = signed_in(client, "alice")
    copied = {"Cookie": f"owner_session={client.cookies.get('owner_session')}"}
    assert TestClient(host, base_url=URL).get("/api/me", headers=copied).status_code == 200

    assert client.get("/api/me", headers={"Cookie": "owner_session=é.é".encode()}).status_code == 401
    assert client.delete("/api/session", headers={"X-CSRF-Token": "é".encode()}).status_code == 403
    assert client.put("/api/sharing", headers={"X-CSRF-Token": "é".encode()},
                      json={"reasons": True, "availability": False, "limits": []}).status_code == 403

    assert client.delete("/api/session", headers=csrf).status_code == 200
    assert TestClient(host, base_url=URL).get("/api/me", headers=copied).status_code == 401
    signed_in(client, "alice")
    assert client.get("/api/me").status_code == 200
    assert TestClient(host, base_url=URL).get("/api/me", headers=copied).status_code == 401


def test_cloud_mode_requires_the_proxy_key_before_sign_in_and_with_a_valid_cookie(tmp_path):
    public = "https://web.example.run.app"
    accounts = Accounts(tmp_path / "accounts.sqlite")
    accounts.add("alice", "Alice", "America/Los_Angeles", "alice")
    sessions = Sessions(b"test-session-secret", accounts.session_generation, secure=True)
    app, _ = owner_app_for("alice", tmp_path, sessions=sessions)
    host = build_host(accounts, sessions, {"alice": SimpleNamespace(owner_app=app)}, None, None, None, public,
                      web_dist=tmp_path / "no-dist", proxy_token="k" * 40)
    direct = TestClient(host, base_url=public)
    login = {"username": "alice", "password": "alice"}
    assert direct.post("/api/session", json=login).status_code == 403
    assert direct.get("/api/hello").status_code == 403
    proxied = TestClient(host, base_url=public, headers={"X-App-Proxy-Token": "k" * 40})
    response = proxied.post("/api/session", json=login)
    assert response.status_code == 200 and "secure" in response.headers["set-cookie"].lower()
    cookie = {"Cookie": f"owner_session={proxied.cookies.get('owner_session')}"}
    assert proxied.get("/api/me").status_code == 200
    assert direct.get("/api/me", headers=cookie).status_code == 403
    assert direct.get("/api/me", headers={**cookie, "X-App-Proxy-Token": "k" * 39}).status_code == 403


def test_turn_progress_is_read_only_by_its_signed_in_owner(tmp_path):
    from types import SimpleNamespace
    alice_intake, bob_intake = SimpleNamespace(), SimpleNamespace()
    alice_app, _ = owner_app_for("alice", tmp_path, intake=alice_intake)
    bob_app, _ = owner_app_for("bob", tmp_path, intake=bob_intake)
    client = host_for(tmp_path, {"alice": alice_app, "bob": bob_app})
    alice_intake.progress.step("turn-operation-01", "Searching for board game cafes")
    assert client.get("/api/progress/turn-operation-01").status_code == 401
    signed_in(client, "bob")
    assert client.get("/api/progress/turn-operation-01").json()["label"] is None
    signed_in(client, "alice")
    assert client.get("/api/progress/turn-operation-01").json()["label"] == "Searching for board game cafes"


def test_inspector_is_absent_unless_switched_on_and_never_returns_prompts(tmp_path):
    from representative.chat.inspector import Inspector
    client, _ = app_for("alice", tmp_path)
    signed_in(client, "alice")
    assert client.get("/api/me").json()["inspect"] is False
    assert client.get("/api/turns/turn-operation-01/details").status_code == 404
    assert client.get("/api/groups/g1/details").status_code == 404

    data = tmp_path / "state"
    (data / "intake").mkdir(parents=True)
    (data / "intake" / "draft01.jsonl").write_text("\n".join(json.dumps(e) for e in [
        {"role": "owner", "text": "Dinner Friday", "operation_id": "turn-operation-01", "at": 10.0},
        {"role": "rejection", "error": "dates: required", "operation_id": "turn-operation-01", "at": 11.0},
        {"role": "intake", "text": "Who's coming?", "operation_id": "turn-operation-01", "at": 13.0}]), encoding="utf-8")
    (data / "model_calls.jsonl").write_text("\n".join(json.dumps(e) for e in [
        {"event": "intent", "operation": "turn-operation-01", "model": "m", "at": 10.5},
        {"event": "outcome", "outcome": "completed", "operation": "turn-operation-01", "purpose": "intake", "model": "m",
         "provider": "p", "seconds": 1.2, "prompt_tokens": 900, "completion_tokens": 80, "at": 10.9, "messages": "secret"},
        {"event": "outcome", "outcome": "completed", "operation": "other-operation", "model": "m", "at": 12.0}]), encoding="utf-8")
    app, _ = owner_app_for("carol", tmp_path, inspector=Inspector(data))
    client = host_for(tmp_path, {"carol": app})
    signed_in(client, "carol")
    assert client.get("/api/me").json()["inspect"] is True
    steps = client.get("/api/turns/turn-operation-01/details?draft_id=draft01").json()["steps"]
    assert [s["kind"] for s in steps] == ["model", "rejected"]
    assert steps[0]["prompt_tokens"] == 900 and "messages" not in steps[0]
    assert steps[1]["reasons"] == ["dates: required"]
    assert client.get("/api/turns/turn-operation-01/details?draft_id=../x").status_code == 422


def test_removed_group_membership_revokes_local_grant_without_sending_a_withdrawal(tmp_path):
    async def scenario():
        coordinator = Coordinator()
        membership = Membership(coordinator, tmp_path / "grants.json", tmp_path / "sharing.json")
        await membership.sync(await coordinator.home())
        before = json.loads(membership.grants_path.read_text())["g1"]
        await membership.sync({"groups": [{"id": "g1", "left": True}], "invitations": []})
        grant = json.loads(membership.grants_path.read_text())["g1"]
        assert grant["revoked"] and grant["withdrawn"] and grant["operations"] == []
        assert grant["revision"] == before["revision"] + 1
        await membership.sync({"groups": [{"id": "g1", "left": True}], "invitations": []})
        assert json.loads(membership.grants_path.read_text())["g1"] == grant
    asyncio.run(scenario())


def test_notes_and_rules_save_without_waiting_for_the_group_check(tmp_path):
    notifier = Notifier()
    client, _ = app_for("alice", tmp_path, notifier=notifier, notes=Notes())
    csrf = signed_in(client, "alice")
    saved = client.put("/api/notes/1", json={"content": "I like tacos.", "etag": "e1"}, headers=csrf)
    assert saved.status_code == 200 and saved.json()["notices"] == []
    assert saved.json()["change"]["record"]["etag"] == "e2"
    assert (notifier.requested, notifier.calls) == (1, 0)  # the check is requested, not awaited
    stale = client.put("/api/notes/1", json={"content": "Another edit.", "etag": "e1"}, headers=csrf)
    assert stale.status_code == 412 and notifier.requested == 1  # a refused save checks nothing
    rule = {"id": "no-seafood", "kind": "soft", "text": "No seafood", "scope": "Any group"}
    wish = client.post("/api/rules", json={"rule": rule, "revision": 1}, headers=csrf)
    assert wish.status_code == 200 and wish.json()["notices"] == []
    assert (notifier.requested, notifier.calls) == (2, 0)


class SlowCoordinator(Coordinator):
    """Each answer takes 0.2 s; `friends_down` makes the friends read fail as an unreachable coordinator would."""

    def __init__(self, friends_down=False):
        super().__init__()
        self.friends_down = friends_down

    async def home(self):
        await asyncio.sleep(0.2)
        return await super().home()

    async def friends(self):
        await asyncio.sleep(0.2)
        if self.friends_down:
            raise httpx.ConnectError("coordinator unreachable")
        return {"friends": [], "incoming": [{"username": "bob"}], "outgoing": []}


def test_home_reads_the_groups_and_the_friend_requests_together(tmp_path):
    client, _ = app_for("alice", tmp_path, coordinator=SlowCoordinator())
    signed_in(client, "alice")
    started = time.monotonic()
    home = client.get("/api/home").json()
    assert time.monotonic() - started < 0.35  # one after another would take 0.4 s
    assert home["offline"] is False and home["friend_requests"] == [{"username": "bob"}]
    assert [i["group_id"] for i in home["invitations"]] == ["g1"]


def test_home_is_offline_when_either_read_fails(tmp_path):
    client, _ = app_for("alice", tmp_path, coordinator=SlowCoordinator(friends_down=True))
    signed_in(client, "alice")
    assert client.get("/api/home").json()["offline"] is True
