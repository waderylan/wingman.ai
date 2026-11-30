"""The owner's app API: own hostname, own password and session, CSRF on every change, direct edits on the same
write path as chat (they notify affected groups), must-haves held for confirmation, and auto-join with the
owner's default sharing. No servers or models run."""

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from representative.agent.membership import Membership
from representative.agent.owner_writes import OwnerWrites
from representative.chat.api import build_owner_app
from representative.disclosure.probing import RequestLedger
from representative.tools import preferences
from representative.tools.nextcloud import Stale

ROOT = Path(__file__).resolve().parents[2]
DOMAINS = {p.stem: json.loads(p.read_text()) for p in (ROOT / "domains").glob("*.json")}


class Coordinator:
    def __init__(self):
        self.joined = []

    async def home(self):
        invitations = [] if self.joined else [{"group_id": "g1", "title": "Review", "domain": "plan",
                                               "fields": ["activity", "cost_per_person_usd"]}]
        return {"groups": [], "pending": [], "reopen": [], "invitations": invitations}

    async def join(self, group_id, operations):
        self.joined.append((group_id, operations))

    async def decide(self, *args):
        raise AssertionError("no decision in these tests")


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

    async def context_changed(self):
        self.calls += 1
        return ["Review · re-checking"]


class NoChat:
    async def resolve(self, thread, choice):
        return {"changes": [await self.writes.resolve(thread, choice)]}


def app_for(persona: str, tmp_path: Path, coordinator=None, notifier=None, intake=None):
    prefs = tmp_path / f"{persona}-preferences.json"
    prefs.write_text(json.dumps({"revision": 1, "preferences": []}))
    profile = {"id": persona, "name": persona.title(), "timezone": "America/Los_Angeles"}
    credentials = {"owner_password": persona, "session_secret": f"{persona}-secret"}
    writes = OwnerWrites(Calendar(), None, prefs, DOMAINS, notifier or Notifier(), InMemorySaver())
    chat = NoChat()
    chat.writes = writes
    coordinator = coordinator or Coordinator()
    membership = Membership(coordinator, tmp_path / f"{persona}-grants.json", tmp_path / f"{persona}-sharing.json")
    url = f"http://{persona}.localhost:9201"
    app = build_owner_app(profile, url, credentials, coordinator, InMemorySaver(), writes, chat, intake, membership,
                          RequestLedger(tmp_path / f"{persona}.sqlite"), web_dist=tmp_path / "no-dist")
    return TestClient(app, base_url=url), prefs


def signed_in(client: TestClient, password: str) -> dict:
    response = client.post("/api/session", json={"password": password})
    assert response.status_code == 200
    assert "domain=" not in response.headers["set-cookie"].lower()  # host-only cookie
    return {"X-CSRF-Token": client.get("/api/me").json()["csrf"]}


@pytest.mark.parametrize("failure", ["store", "network"])
def test_private_status_outage_returns_a_recoverable_error(tmp_path, monkeypatch, failure):
    import httpx
    from representative.agent.loop import ToolInputError

    async def unavailable(self, message, operation_id):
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
            return {"reply": "The reply took too long; your saved setup is retained. Try again.",
                    "retryable": self.retryable, "ready": False, "action": "continue"}
    intake = IntakeResult()
    client, _ = app_for("alice", tmp_path, coordinator=Directory(), intake=intake)
    headers = signed_in(client, "alice")
    payload = {"message": "Plan something together", "draft_id": "draft001", "operation_id": "retry-intake-01"}
    failed = client.post("/api/intake", headers=headers, json=payload)
    assert failed.status_code == 503 and "saved setup" in failed.json()["detail"]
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


def test_edit_request_stop_revokes_immediately_and_rebases_unapplied_terms(tmp_path):
    import copy

    from representative.agent.intake import Intake
    from representative.models.client import Completion, ToolCall
    from schemas.proposals import domains

    class ResearchCoordinator(Coordinator):
        def __init__(self):
            super().__init__()
            self.actions = []
            self.current = {"id": "g1", "domain": "plan", "title": "Dinner", "state": "Revising",
                "request_revision": 1, "research_revision": 0, "current_version": 0,
                "members": [{"owner_id": "alice", "name": "Alice", "role": "organizer"},
                            {"owner_id": "bob", "name": "Bob", "role": "participant"}],
                "request": {"title": "Dinner", "timezone": "America/Los_Angeles", "details": "Original terms",
                    "values": {"activity": "Dinner", "earliest": "2030-01-10T18:00:00-08:00",
                               "latest": "2030-01-10T21:00:00-08:00"},
                    "research": {"enabled": True, "allow_new_options": True, "sources": []}}}

        async def group(self, group_id):
            return {"group": copy.deepcopy(self.current)}

        async def users(self):
            return {"users": [{"id": "alice", "name": "Alice"}, {"id": "bob", "name": "Bob"}]}

        async def action(self, group_id, operation, body=None):
            self.actions.append(operation)
            assert operation == "research/stop"
            self.current["request"]["research"].update(enabled=False, allow_new_options=False)
            self.current["research_revision"] += 1
            return {"research_revision": self.current["research_revision"]}

    class StopModel:
        async def complete(self, messages, tools):
            fields = tools[0]["function"]["parameters"]["properties"]["values"]["properties"]
            arguments = {"values": dict.fromkeys(fields), "search_mode": "stop",
                         "context_edits": [{"before": "Original terms", "after": "Bring a projector."}], "duration_quote": None, "rename_title": False,
                         "people_changes": {"add": [], "remove": []},
                         "action": "continue", "needs_clarification": False}
            return Completion(content="", tool_calls=[ToolCall("stop", "update_draft", arguments)],
                              finish_reason="tool_calls", provider="simulated", model="simulated", usage={}, seconds=0)

    profile = {"id": "alice", "name": "Alice", "timezone": "America/Los_Angeles"}
    intake = Intake(profile, domains(), StopModel(), tmp_path / "intake")
    coordinator = ResearchCoordinator()
    client, _ = app_for("alice", tmp_path, coordinator=coordinator, intake=intake)
    csrf = signed_in(client, "alice")
    original = client.get("/api/groups/g1/intake").json()
    response = client.post("/api/groups/g1/intake", headers=csrf,
        json={"message": "Stop public search and add that we should bring a projector.", "draft_id": original["draft_id"]})
    assert response.status_code == 200
    stopped = response.json()
    assert "Public search stopped." in stopped["reply"]
    assert coordinator.actions == ["research/stop"]
    assert not coordinator.current["request"]["research"]["enabled"]
    assert coordinator.current["request"]["details"] == "Original terms"
    assert coordinator.current["request_revision"] == 1
    assert stopped["request_revision"] == 1 and stopped["research_revision"] == 1
    assert stopped["draft_id"] != original["draft_id"]
    reloaded = client.get("/api/groups/g1/intake").json()
    assert reloaded["draft_id"] == stopped["draft_id"]
    assert reloaded["request"]["details"] == "Bring a projector."
    assert not reloaded["request"]["research"]["enabled"]


def test_each_app_answers_its_own_owner_on_its_own_hostname(tmp_path):
    alice, _ = app_for("alice", tmp_path)
    bob, _ = app_for("bob", tmp_path)
    moved = alice.get("/api/me", headers={"Host": "127.0.0.1:9201"}, follow_redirects=False)
    assert moved.status_code == 307 and moved.headers["location"] == "http://alice.localhost:9201/api/me"
    assert alice.get("/api/me").status_code == 401
    assert alice.post("/api/session", json={"password": "bob"}).status_code == 401
    signed_in(alice, "alice")
    assert alice.get("/api/me").json()["name"] == "Alice"
    bob.cookies.set("owner_session_bob", alice.cookies.get("owner_session_alice"))
    assert bob.get("/api/me").status_code == 401  # Alice's session is not signed with Bob's secret
    assert alice.put("/api/sharing", json={"reasons": True, "availability": False, "limits": []}).status_code == 403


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


def test_sign_in_attempts_are_limited_per_owner_app(tmp_path):
    from representative.chat.api import SIGN_IN_LIMIT

    alice, _ = app_for("alice", tmp_path)
    bob, _ = app_for("bob", tmp_path)
    for _ in range(SIGN_IN_LIMIT):
        assert alice.post("/api/session", json={"password": "wrong"}).status_code == 401
    limited = alice.post("/api/session", json={"password": "alice"})
    assert limited.status_code == 429 and limited.headers["Retry-After"] == "60"
    signed_in(bob, "bob")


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
