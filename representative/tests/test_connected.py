"""Connected accounts: Check against the text-only plug-in's real A2A app (in process, fake model), connected
provisioning, the connected owner app (no hosted routes, chat relayed with the chat key only, Check again),
reconnect and the switch to hosted. No servers, models or Nextcloud run."""

import asyncio
import importlib.util
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from representative.accounts import Accounts
from representative.chat.api import build_owner_app
from representative.chat.host import build_host
from representative.chat.inspector import RelayInspector
from representative.connected import relay as relay_module
from representative.connected import connect as connect_module
from representative.connected.connect import ConnectError, check, read_card
from representative.connected.relay import ChatRelay
from representative.connected.runtime import Connected, ConnectedMembership
from representative.provisioning import Provisioner
from representative.schemas import validation_errors
from schemas.proposals import proposal_errors
from schemas.reply_format import reply_format
from representative.service import Service
from representative.accounts import Taken
from representative.tests.test_accounts import FakeEnrollment, FakeNextcloud
from representative.tests.test_owner_api import DOMAINS, SESSIONS, URL, signed_in

ROOT = Path(__file__).resolve().parents[2]
AGENT = "http://agent.test"
GROUPS, CHAT, OWNER_TOKEN = "groups-key-0123456789", "chat-key-0123456789", "owner-token-0123456789"
PROFILE = {"id": "nora", "name": "Nora", "timezone": "America/Los_Angeles", "simulated": False}


def text_agent(tmp_path: Path, public_url: str = AGENT, reply: str = "Sure.", delay: float = 0.0, model=None):
    """The text-only plug-in's own app with a fake model; it imports nothing from this service."""
    spec = importlib.util.spec_from_file_location("text_agent_main", ROOT / "plugins" / "text-agent" / "main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    data = tmp_path / "agent"
    data.mkdir(exist_ok=True)
    persona = ROOT / "data" / "personas" / "erin"
    shutil.copy(persona / "profile.json", data)
    shutil.copy(persona / "calendar.ics", data)
    (data / "preferences.json").write_text(json.dumps({"revision": 1, "preferences": []}))
    (data / "credentials.json").write_text(json.dumps({"coordinator_token": GROUPS, "chat_token": CHAT}))

    async def ask(messages):
        await asyncio.sleep(delay)
        return reply

    return module.build_app({"persona": "erin", "data_dir": str(data), "a2a": {"public_url": public_url}, "model": {}},
                            ask=model or ask)


class Recording(httpx.AsyncBaseTransport):
    """Passes each request to the app and keeps a copy of it."""

    def __init__(self, app):
        self.inner = httpx.ASGITransport(app=app)
        self.requests: list[httpx.Request] = []

    async def handle_async_request(self, request):
        await request.aread()
        self.requests.append(request)
        return await self.inner.handle_async_request(request)


def connected(agent_url: str = AGENT) -> dict:
    return {"url": agent_url, "rpc_url": f"{agent_url}/a2a/jsonrpc", "name": "Nora's agent", "chat": True,
            "owner_token": OWNER_TOKEN, "coordinator_token": GROUPS, "chat_token": CHAT}


@pytest.fixture(autouse=True)
def local_agents(monkeypatch):
    monkeypatch.setenv("ALLOW_LOCAL_AGENT_URLS", "1")


def test_check_passes_an_agent_that_enforces_the_keys_it_was_given(tmp_path):
    transport = httpx.ASGITransport(app=text_agent(tmp_path, reply=VERDICT_TEXT))
    card = asyncio.run(read_card(AGENT, transport))
    assert card == {"url": AGENT, "rpc_url": f"{AGENT}/a2a/jsonrpc", "name": "Erin's representative (text-only)",
                    "chat": True}
    asyncio.run(check({**card, "coordinator_token": GROUPS, "chat_token": CHAT}, transport))
    with pytest.raises(ConnectError, match="It refused the Groups key"):
        asyncio.run(check({**card, "coordinator_token": "not-installed", "chat_token": CHAT}, transport))
    with pytest.raises(ConnectError, match="It refused the Chat key"):
        asyncio.run(check({**card, "coordinator_token": GROUPS, "chat_token": "not-installed"}, transport))
    with pytest.raises(ConnectError, match="It didn't answer a sample plan check. Check the Groups key."):
        asyncio.run(check({**card, "coordinator_token": CHAT, "chat_token": GROUPS}, transport))


def test_check_refuses_an_agent_that_accepts_a_wrong_key(tmp_path):
    agent = text_agent(tmp_path, reply=VERDICT_TEXT)

    async def any_key(scope, receive, send):
        if scope["type"] == "http":
            headers = [(k, v) for k, v in scope["headers"] if k != b"authorization"]
            scope = {**scope, "headers": [*headers, (b"authorization", f"Bearer {GROUPS}".encode())]}
        await agent(scope, receive, send)

    with pytest.raises(ConnectError, match="It accepted a wrong key"):
        asyncio.run(check({**connected(), "chat_token": None}, httpx.ASGITransport(app=any_key)))


class ScriptedAgent:
    """A bare A2A JSON-RPC app: each key's SendMessage makes a task that works for one poll, then completes with
    the parts given for that key. `sent` keeps every SendMessage as (key, params)."""

    def __init__(self, groups_parts, chat_parts=None, stays_working=False):
        self.parts = {GROUPS: groups_parts, CHAT: chat_parts or [{"text": "Sure."}]}
        self.stays_working = stays_working
        self.sent, self.tasks = [], {}

    async def __call__(self, scope, receive, send):
        body = b""
        while True:
            event = await receive()
            body += event.get("body", b"")
            if not event.get("more_body"):
                break
        key = dict(scope["headers"]).get(b"authorization", b"").decode().removeprefix("Bearer ")
        if key not in self.parts:
            status, reply = 401, {"error": "unauthorized"}
        else:
            request = json.loads(body)
            status, reply = 200, {"jsonrpc": "2.0", "id": request["id"]}
            if request["method"] == "SendMessage":
                self.sent.append((key, request["params"]))
                task_id = f"task-{len(self.sent)}"
                self.tasks[(key, task_id)] = 0
                reply["result"] = {"task": {"id": task_id, "status": {"state": "TASK_STATE_SUBMITTED"}}}
            elif (key, request["params"]["id"]) not in self.tasks:
                reply["error"] = {"code": -32001, "message": "Task not found"}
            else:
                task_id = request["params"]["id"]
                self.tasks[(key, task_id)] += 1
                done = self.tasks[(key, task_id)] > 1 and not self.stays_working
                task = {"id": task_id, "status": {"state": "TASK_STATE_COMPLETED" if done else "TASK_STATE_WORKING"}}
                if done:
                    task["artifacts"] = [{"artifactId": "a", "parts": self.parts[key]}]
                reply["result"] = task
        payload = json.dumps(reply).encode()
        await send({"type": "http.response.start", "status": status, "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": payload})


@pytest.fixture
def quick_polls(monkeypatch):
    monkeypatch.setattr(connect_module, "SAMPLE_POLL_SECONDS", 0.01)


VERDICT_TEXT = 'Works for me.\n{"verdict": "acceptable", "reasons": []}'
EVALUATION = {"type": "Evaluation", "verdict": "objection", "reasons": [{"category": "schedule_conflict"}]}


@pytest.mark.parametrize("parts", [[{"text": VERDICT_TEXT}], [{"data": EVALUATION}]], ids=["text", "data"])
def test_check_sends_one_sample_plan_check_on_the_groups_key_and_passes_a_verdict(parts, quick_polls):
    agent = ScriptedAgent(parts)
    asyncio.run(check(connected(), httpx.ASGITransport(app=agent)))
    [(key, params)] = agent.sent
    assert key == GROUPS and params["configuration"] == {"returnImmediately": True}
    data, text = params["message"]["parts"]
    assert validation_errors("evaluate-proposal.schema.json", data["data"]) == []
    assert proposal_errors(data["data"]["domain"], data["data"]["fields"], data["data"]["terms"]) == []
    assert datetime.fromisoformat(data["data"]["terms"]["start"]) > datetime.now(timezone.utc)
    assert data["data"]["group_id"] == "connect-check" and text["text"] == reply_format()


@pytest.mark.parametrize("parts", [[{"text": "Happy to chat about your week."}], [{"text": '{"verdict": "maybe"}'}],
                                   [{"data": {"verdict": "maybe"}}]], ids=["prose", "bad text verdict", "bad data verdict"])
def test_check_fails_when_the_groups_key_answers_without_a_verdict(parts, quick_polls):
    with pytest.raises(ConnectError, match="It didn't answer a sample plan check. Check the Groups key.$"):
        asyncio.run(check(connected(), httpx.ASGITransport(app=ScriptedAgent(parts))))


def test_check_fails_when_the_sample_plan_check_does_not_finish_in_time(monkeypatch, quick_polls):
    monkeypatch.setattr(connect_module, "SAMPLE_SECONDS", 0.2)
    with pytest.raises(ConnectError, match="It didn't answer a sample plan check in time.$"):
        asyncio.run(check(connected(), httpx.ASGITransport(app=ScriptedAgent([{"text": VERDICT_TEXT}],
                                                                            stays_working=True))))


@pytest.mark.parametrize("answer", [
    [],
    {"result": {"id": "sample", "status": {}}},
    {"result": {"id": {}, "status": {"state": "TASK_STATE_COMPLETED"}}},
    {"result": {"id": "sample", "status": {"state": "TASK_STATE_COMPLETED"}, "artifacts": None}},
    {"result": {"id": "sample", "status": {"state": "TASK_STATE_COMPLETED"},
                "artifacts": [{"parts": [None]}]}},
    {"error": {"code": -32603}, "result": {"id": "sample", "status": {"state": "TASK_STATE_COMPLETED"},
                                           "artifacts": [{"parts": [{"text": VERDICT_TEXT}]}]}},
], ids=["non-object", "missing-state", "invalid-id", "null-artifacts", "invalid-part", "error-with-result"])
def test_check_reports_a_failed_sample_for_malformed_agent_answers(answer):
    def respond(request):
        if request.headers["Authorization"] not in (f"Bearer {GROUPS}", f"Bearer {CHAT}"):
            return httpx.Response(401)
        body = json.loads(request.content)
        return httpx.Response(200, json=answer if body["method"] == "SendMessage" else {"error": {"code": -32001}})

    with pytest.raises(ConnectError, match="It didn't answer a sample plan check. Check the Groups key.$"):
        asyncio.run(check(connected(), httpx.MockTransport(respond)))


@pytest.mark.parametrize("answer", [[], {"error": None}])
def test_check_reports_a_refused_key_for_malformed_task_not_found_answers(answer):
    def respond(request):
        return httpx.Response(200, json=answer) if request.headers["Authorization"] == f"Bearer {GROUPS}" else httpx.Response(401)

    with pytest.raises(ConnectError, match="It refused the Groups key$"):
        asyncio.run(check(connected(), httpx.MockTransport(respond)))


def test_a_card_pointing_outside_its_address_or_a_disallowed_address_is_refused(tmp_path, monkeypatch):
    transport = httpx.ASGITransport(app=text_agent(tmp_path, public_url="http://elsewhere.test"))
    with pytest.raises(ConnectError, match="Its card points somewhere else"):
        asyncio.run(read_card(AGENT, transport))
    with pytest.raises(ConnectError, match="No agent at that address"):
        asyncio.run(read_card(f"{AGENT}/nothing-here", httpx.ASGITransport(app=text_agent(tmp_path))))
    monkeypatch.delenv("ALLOW_LOCAL_AGENT_URLS")
    with pytest.raises(ConnectError, match="That address isn't allowed"):
        asyncio.run(read_card(AGENT, transport))


class Enrollment(FakeEnrollment):
    """Also replaces agent records; `fail_replace` makes the next replacement fail."""

    def __init__(self, accounts=None):
        super().__init__()
        self.accounts = accounts
        self.fail_replace = False

    def enroll(self, owner_id, *args):
        assert self.accounts is None or self.accounts.get(owner_id) is None  # the account row comes last
        super().enroll(owner_id, *args)
        self.owners[owner_id]["coordinator_token"] = args[-1]

    def replace_agent(self, owner_id, a2a_url, coordinator_token):
        if self.fail_replace:
            self.fail_replace = False
            raise httpx.ConnectError("the coordinator is unavailable")
        self.owners[owner_id].update(a2a_url=a2a_url, coordinator_token=coordinator_token)


def connected_account(tmp_path, groups=None) -> tuple[Provisioner, Path]:
    accounts = Accounts(tmp_path / "accounts.sqlite")
    provisioner = Provisioner(tmp_path / "state", "http://a2a.test/", FakeNextcloud(), Enrollment(accounts), accounts)
    provisioner.create_connected(PROFILE, "long enough", connected())
    state = tmp_path / "state" / "nora"
    if groups:
        (state / "memberships.json").write_text(json.dumps(groups))
    return provisioner, state


def test_a_connected_sign_up_enrolls_the_agent_without_nextcloud_and_undoes_a_failed_enrollment(tmp_path):
    provisioner, state = connected_account(tmp_path)
    credentials = json.loads((state / "credentials.json").read_text())
    assert provisioner.nextcloud.users == set() and "nextcloud" not in credentials
    assert provisioner.coordinator.owners["nora"]["a2a_url"] == AGENT
    assert provisioner.coordinator.owners["nora"]["owner_token"] == OWNER_TOKEN
    assert credentials["agent"]["url"] == AGENT and credentials["chat_token"] == CHAT
    assert provisioner.accounts.representative("nora") == "connected"
    assert not (state / "preferences.json").exists() and not (state / "grants.json").exists()

    (tmp_path / "other").mkdir()
    accounts = Accounts(tmp_path / "other" / "accounts.sqlite")
    enrollment = Enrollment(accounts)
    enrollment.fail_next = True
    failing = Provisioner(tmp_path / "other" / "state", "http://a2a.test/", FakeNextcloud(), enrollment, accounts)
    with pytest.raises(RuntimeError):
        failing.create_connected(PROFILE, "long enough", connected())
    assert not (tmp_path / "other" / "state" / "nora").exists() and accounts.get("nora") is None
    assert enrollment.owners == {}

    (tmp_path / "third").mkdir()
    accounts = Accounts(tmp_path / "third" / "accounts.sqlite")
    taken = Provisioner(tmp_path / "third" / "state", "http://a2a.test/", FakeNextcloud(["nora"]), Enrollment(accounts), accounts)
    with pytest.raises(Taken):
        taken.create_connected(PROFILE, "long enough", connected())
    assert accounts.get("nora") is None


class Coordinator:
    """The coordinator's owner API: one planning group, one agreed group, and any ContextChanged sent."""

    def __init__(self):
        self.notices, self.joined = [], []

    async def home(self):
        return {"groups": [{"id": "g1", "state": "Evaluating", "current_proposal_id": "g1-v2", "left": False},
                           {"id": "g2", "state": "Agreed", "current_proposal_id": "g2-v1", "left": False}],
                "pending": [], "reopen": [], "invitations": [{"group_id": "g3", "title": "Lunch", "domain": "plan",
                                                              "fields": ["start", "end"]}]}

    async def friends(self):
        return {"friends": [], "incoming": [], "outgoing": []}

    async def group(self, group_id):
        return {"group": {"id": group_id, "current_proposal_id": f"{group_id}-v2", "members": []}, "proposals": []}

    async def join(self, group_id, operations):
        self.joined.append((group_id, operations))

    async def context_changed(self, message):
        assert validation_errors("context-changed.schema.json", message) == []
        self.notices.append(message)
        return {"reevaluating": True, "group_title": "Dinner"}

    async def decide(self, *args):
        raise AssertionError("no decision in these tests")


def connected_client(tmp_path, transport, coordinator=None):
    """The host with one connected account whose chat goes to `transport`."""
    coordinator = coordinator or Coordinator()
    membership = ConnectedMembership(coordinator, tmp_path / "memberships.json", tmp_path / "sharing.json")
    relay = ChatRelay(tmp_path, {"url": AGENT, "rpc_url": f"{AGENT}/a2a/jsonrpc", "name": "Nora's agent", "chat": True},
                      CHAT, transport=transport)
    app = build_owner_app(PROFILE, SESSIONS, coordinator, InMemorySaver(), SimpleNamespace(), membership, DOMAINS,
                          Connected({"name": "Nora's agent"}, relay, coordinator, membership))
    store = Accounts(tmp_path / "accounts.sqlite")
    store.add("nora", "Nora", "America/Los_Angeles", "nora", representative="connected")
    host = build_host(store, SESSIONS, {"nora": SimpleNamespace(owner_app=app)}, None, None, None, URL,
                      web_dist=tmp_path / "none")
    return TestClient(host, base_url=URL), coordinator, membership


def test_a_connected_account_has_no_hosted_routes_and_says_what_it_is(tmp_path):
    client, coordinator, membership = connected_client(tmp_path, Recording(text_agent(tmp_path)))
    with client:
        headers = signed_in(client, "nora")
        assert client.get("/api/me").json()["representative"] == {"kind": "connected", "name": "Nora's agent",
                                                                   "chat": True}
        for method, path in (("GET", "/api/calendar?start=a&end=b"), ("GET", "/api/notes"), ("GET", "/api/rules"),
                             ("PUT", "/api/sharing"), ("PUT", "/api/groups/g1/sharing"), ("POST", "/api/chat/start"),
                             ("GET", "/api/setup"), ("POST", "/api/questions/q1/answer"), ("GET", "/api/refused"),
                             ("POST", "/api/confirm/t1"), ("POST", "/api/lockouts/g1/reset")):
            assert client.request(method, path, headers=headers, json={}).status_code == 404, path
        home = client.get("/api/home").json()
        assert (home["questions"], home["confirmations"], home["lockouts"], home["calendar_sync"]) == ([], [], [], {})
        assert coordinator.joined == [("g3", ["verdict", "reason_categories"])]
        assert json.loads((tmp_path / "memberships.json").read_text())["g3"]["operations"] == ["verdict", "reason_categories"]


def test_chat_goes_to_the_agent_with_the_chat_key_only_and_a_retry_reaches_the_same_task(tmp_path, monkeypatch):
    monkeypatch.setattr(relay_module, "REPLY_SECONDS", 0.3)
    monkeypatch.setattr(relay_module, "POLL_SECONDS", 0.05)
    transport = Recording(text_agent(tmp_path, reply="Tuesday works.", delay=0.6))
    client, _, _ = connected_client(tmp_path, transport)
    with client:
        headers = signed_in(client, "nora")
        body = {"message": "Am I free Tuesday?", "operation_id": "chat-operation-01"}
        first = client.post("/api/chat", headers=headers, json=body)
        assert first.status_code == 504 and first.json()["detail"] == "No reply yet"
        asyncio.run(asyncio.sleep(0.6))
        second = client.post("/api/chat", headers=headers, json=body)
        assert second.status_code == 200 and second.json()["text"] == "Tuesday works."
        assert client.post("/api/chat", headers=headers, json=body).json() == second.json()
        entries = client.get("/api/chat").json()["entries"]
    assert [(e["role"], e["text"], e["operation_id"]) for e in entries] == [
        ("owner", "Am I free Tuesday?", "chat-operation-01"), ("representative", "Tuesday works.", "chat-operation-01")]
    sent = [json.loads(r.content) for r in transport.requests]
    assert [m["method"] for m in sent].count("SendMessage") == 1
    assert sent[0]["params"]["message"]["messageId"] == "chat-operation-01"
    for request in transport.requests:
        assert request.headers["authorization"] == f"Bearer {CHAT}"
        assert OWNER_TOKEN not in str(request.headers) + request.content.decode()
        assert GROUPS not in str(request.headers) + request.content.decode()
    [row] = RelayInspector(tmp_path).turn("chat-operation-01")
    assert row["kind"] == "a2a" and row["status"] == "TASK_STATE_COMPLETED" and row["agent"] == "Nora's agent"
    assert "SendMessage" in row["request"] and "Tuesday works." in row["reply"]


class Refusing(Coordinator):
    async def context_changed(self, message):
        return {"detail": "This plan is already agreed"}


def test_check_again_sends_context_changed_for_the_current_plan_and_shows_a_refusal(tmp_path):
    client, coordinator, _ = connected_client(tmp_path, Recording(text_agent(tmp_path)))
    with client:
        headers = signed_in(client, "nora")
        assert client.post("/api/groups/g1/check-again").status_code == 403
        assert client.post("/api/groups/g1/check-again", headers=headers).json()["reevaluating"] is True
    [notice] = coordinator.notices
    assert notice["proposal_id"] == "g1-v2" and notice["group_id"] == "g1"
    assert validation_errors("context-changed.schema.json", notice) == []
    (tmp_path / "refused").mkdir()
    client, _, _ = connected_client(tmp_path / "refused", Recording(text_agent(tmp_path)), Refusing())
    with client:
        refused = client.post("/api/groups/g1/check-again", headers=signed_in(client, "nora"))
    assert (refused.status_code, refused.json()["detail"]) == (409, "This plan is already agreed")


def service_for(provisioner: Provisioner, tmp_path: Path, opened: list, coordinator=None) -> Service:
    service = Service(tmp_path / "state", URL, "http://coordinator.test", provisioner.accounts, provisioner, None, None)
    closed = []

    async def close():
        closed.append(True)

    async def resend():
        pass

    async def open_runtime(owner_id):
        if opened and isinstance(opened[0], Exception):
            raise opened.pop(0)
        runtime = SimpleNamespace(owner_id=owner_id, a2a_app=None, coordinator=coordinator or Coordinator(), close=close,
                                  resend_and_poll=resend)
        opened.append(runtime)
        return runtime

    service._open = service._open_hosted = open_runtime
    service.runtimes["nora"] = SimpleNamespace(owner_id="nora", a2a_app=None, close=close,
                                               coordinator=coordinator or Coordinator(), resend_and_poll=resend,
                                               membership=SimpleNamespace(lock=asyncio.Lock()))
    service.closed = closed
    return service


JOINED = {"g1": {"revision": 1, "operations": ["verdict", "reason_categories"], "revoked": False, "domain": "plan"}}


def test_reconnect_points_the_agent_record_at_the_new_agent_and_keeps_the_owner_token(tmp_path):
    provisioner, state = connected_account(tmp_path)
    opened = []
    service = service_for(provisioner, tmp_path, opened)
    new = {**connected("http://new-agent.test"), "owner_token": "ignored", "coordinator_token": "new-groups-key",
           "chat_token": None, "chat": False}
    asyncio.run(service.reconnect("nora", new))
    credentials = json.loads((state / "credentials.json").read_text())
    assert credentials["owner_token"] == OWNER_TOKEN and credentials["coordinator_token"] == "new-groups-key"
    assert "chat_token" not in credentials and credentials["agent"]["url"] == "http://new-agent.test"
    assert provisioner.coordinator.owners["nora"]["a2a_url"] == "http://new-agent.test"
    assert service.runtimes["nora"] is opened[0] and service.closed == [True]
    assert [n["group_id"] for n in opened[0].coordinator.notices] == ["g1"]  # the agreed group stays agreed


def test_a_reconnect_whose_runtime_cannot_open_keeps_the_previous_agent(tmp_path):
    provisioner, state = connected_account(tmp_path)
    saved = (state / "credentials.json").read_text()
    service = service_for(provisioner, tmp_path, [RuntimeError("could not open")])
    old = service.runtimes["nora"]
    with pytest.raises(RuntimeError):
        asyncio.run(service.reconnect("nora", {**connected("http://new-agent.test"), "coordinator_token": "new-key"}))
    assert (state / "credentials.json").read_text() == saved
    assert provisioner.coordinator.owners["nora"]["a2a_url"] == AGENT
    assert provisioner.coordinator.owners["nora"]["coordinator_token"] == GROUPS
    assert service.runtimes["nora"] is old and service.closed == []


def test_a_switch_that_fails_part_way_leaves_the_account_connected(tmp_path):
    provisioner, state = connected_account(tmp_path, JOINED)
    saved = (state / "credentials.json").read_text()
    provisioner.coordinator.fail_replace = True
    service = service_for(provisioner, tmp_path, [])
    with pytest.raises(httpx.ConnectError):
        asyncio.run(service.switch_to_hosted("nora"))
    assert provisioner.accounts.representative("nora") == "connected" and provisioner.nextcloud.users == set()
    assert (state / "credentials.json").read_text() == saved and not (state / "grants.json").exists()

    service = service_for(provisioner, tmp_path, [RuntimeError("could not open")])
    with pytest.raises(RuntimeError):
        asyncio.run(service.switch_to_hosted("nora"))
    assert provisioner.accounts.representative("nora") == "connected" and provisioner.nextcloud.users == set()
    assert provisioner.coordinator.owners["nora"]["a2a_url"] == AGENT
    assert provisioner.coordinator.owners["nora"]["coordinator_token"] == GROUPS
    assert (state / "credentials.json").read_text() == saved
    assert not (state / "grants.json").exists() and not (state / "preferences.json").exists()


def test_a_switch_makes_the_account_hosted_with_grants_for_its_groups_and_checks_planning_groups_again(tmp_path):
    provisioner, state = connected_account(tmp_path, JOINED)
    opened = []
    service = service_for(provisioner, tmp_path, opened)
    asyncio.run(service.switch_to_hosted("nora"))
    assert provisioner.accounts.representative("nora") == "hosted" and provisioner.nextcloud.users == {"nora"}
    credentials = json.loads((state / "credentials.json").read_text())
    assert credentials["owner_token"] == OWNER_TOKEN and "chat_token" not in credentials and "agent" not in credentials
    assert credentials["coordinator_token"] != GROUPS and credentials["nextcloud"]["user"] == "nora"
    assert provisioner.coordinator.owners["nora"]["a2a_url"] == "http://a2a.test/a2a/nora"
    assert provisioner.coordinator.owners["nora"]["coordinator_token"] == credentials["coordinator_token"]
    assert json.loads((state / "grants.json").read_text()) == JOINED
    assert service.runtimes["nora"] is opened[0] and [n["group_id"] for n in opened[0].coordinator.notices] == ["g1"]


def test_a_hosted_account_has_no_switch_or_reconnect(tmp_path):
    store = Accounts(tmp_path / "accounts.sqlite")
    store.add("alice", "Alice", "America/Los_Angeles", "alice")
    called = []

    async def switch(owner_id):
        called.append(owner_id)

    host = build_host(store, SESSIONS, {"alice": SimpleNamespace(owner_app=None)}, None, switch, switch, URL,
                      web_dist=tmp_path / "none")
    client = TestClient(host, base_url=URL)
    assert client.post("/api/session", json={"username": "alice", "password": "alice"}).status_code == 200
    headers = {"X-CSRF-Token": SESSIONS.csrf(SESSIONS.read(SimpleNamespace(cookies=client.cookies)))}
    assert client.post("/api/representative/switch", headers=headers).status_code == 404
    assert client.post("/api/representative/reconnect", headers=headers, json={"connect_id": "x"}).status_code == 404
    assert called == []


def test_keys_never_include_the_owner_token_and_a_connected_sign_up_needs_a_passed_check(tmp_path, monkeypatch):
    import representative.chat.host as host_module

    async def card(url):
        return {"url": url, "rpc_url": f"{url}/a2a/jsonrpc", "name": "Nora's agent", "chat": True}

    checks = []

    async def passing(connect):
        checks.append(connect["url"])

    monkeypatch.setattr(host_module, "read_card", card)
    monkeypatch.setattr(host_module, "check", passing)
    signed_up = []

    async def sign_up(username, name, password, timezone, connect):
        signed_up.append(connect)

    client = TestClient(build_host(Accounts(tmp_path / "accounts.sqlite"), SESSIONS, {}, sign_up, None, None, URL,
                                   web_dist=tmp_path / "none"), base_url=URL)
    assert client.post("/api/usernames/check", json={"username": "nora"}).json() == {"available": True}
    assert client.post("/api/usernames/check", json={"username": "No Ra"}).status_code == 422
    keys = client.post("/api/connect/keys", json={"url": AGENT}).json()
    assert set(keys) == {"connect_id", "name", "chat", "groups_key", "chat_key"}
    assert (keys["name"], keys["chat"]) == ("Nora's agent", True) and keys["groups_key"] != keys["chat_key"]
    account = {"username": "nora", "display_name": "Nora", "password": "long enough", "timezone": "America/Los_Angeles",
               "representative": "connected", "connect_id": keys["connect_id"]}
    assert client.post("/api/signup", json=account).status_code == 422 and signed_up == []
    assert client.post("/api/connect/check", json={"connect_id": keys["connect_id"]}).json() == {"connected": True}
    assert client.post("/api/signup", json=account).status_code == 200
    [connect] = signed_up
    assert connect["coordinator_token"] == keys["groups_key"] and connect["chat_token"] == keys["chat_key"]
    assert connect["owner_token"] not in json.dumps(keys)
    assert client.post("/api/connect/check", json={"connect_id": keys["connect_id"]}).status_code == 410  # used


@pytest.fixture
def any_agent_passes(monkeypatch):
    import representative.chat.host as host_module

    async def card(url):
        return {"url": url, "rpc_url": f"{url}/a2a/jsonrpc", "name": "Nora's agent", "chat": False}

    async def passing(connect):
        pass

    monkeypatch.setattr(host_module, "read_card", card)
    monkeypatch.setattr(host_module, "check", passing)


def account(username: str, connect_id: str) -> dict:
    return {"username": username, "display_name": username.title(), "password": "long enough",
            "timezone": "America/Los_Angeles", "representative": "connected", "connect_id": connect_id}


def test_one_connect_finishes_one_sign_up_and_a_failed_one_can_be_tried_again(tmp_path, any_agent_passes):
    signed_up = []

    async def sign_up(username, name, password, timezone, connect):
        if username == "taken":
            raise Taken(username)
        await asyncio.sleep(0.05)
        signed_up.append(username)

    async def run():
        host = build_host(Accounts(tmp_path / "accounts.sqlite"), SESSIONS, {}, sign_up, None, None, URL,
                          web_dist=tmp_path / "none")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url=URL) as client:
            connect_id = (await client.post("/api/connect/keys", json={"url": AGENT})).json()["connect_id"]
            await client.post("/api/connect/check", json={"connect_id": connect_id})
            failed = await client.post("/api/signup", json=account("taken", connect_id))
            both = await asyncio.gather(client.post("/api/signup", json=account("nora", connect_id)),
                                        client.post("/api/signup", json=account("omar", connect_id)))
            return failed.status_code, sorted(r.status_code for r in both)

    assert asyncio.run(run()) == (409, [200, 422])
    assert len(signed_up) == 1


def test_a_connect_finishes_only_the_flow_and_owner_it_was_started_for(tmp_path, any_agent_passes):
    store = Accounts(tmp_path / "accounts.sqlite")
    for owner in ("nora", "omar"):
        store.add(owner, owner.title(), "America/Los_Angeles", owner, representative="connected")
    reconnected, signed_up = [], []

    async def reconnect(owner_id, connect):
        reconnected.append(owner_id)

    async def sign_up(username, name, password, timezone, connect):
        signed_up.append(username)

    runtimes = {owner: SimpleNamespace(owner_app=None) for owner in ("nora", "omar")}
    client = TestClient(build_host(store, SESSIONS, runtimes, sign_up, reconnect, None, URL,
                                   web_dist=tmp_path / "none"), base_url=URL)

    def sign_in(owner):
        client.post("/api/session", json={"username": owner, "password": owner})
        return {"X-CSRF-Token": SESSIONS.csrf(SESSIONS.read(SimpleNamespace(cookies=client.cookies)))}

    def checked(body, headers=None):
        connect_id = client.post("/api/connect/keys", json=body, headers=headers).json()["connect_id"]
        assert client.post("/api/connect/check", json={"connect_id": connect_id}).status_code == 200
        return connect_id

    for_sign_up = checked({"url": AGENT})
    nora = sign_in("nora")
    for_nora = checked({"url": AGENT, "reconnect": True}, nora)
    reconnect_with = lambda headers, connect_id: client.post("/api/representative/reconnect", headers=headers,
                                                             json={"connect_id": connect_id}).status_code
    assert reconnect_with(nora, for_sign_up) == 422
    omar = sign_in("omar")
    assert reconnect_with(omar, for_nora) == 422
    client.cookies.clear()
    assert client.post("/api/signup", json=account("pia", for_nora)).status_code == 422
    assert client.post("/api/connect/keys", json={"url": AGENT, "reconnect": True}).status_code == 401
    nora = sign_in("nora")
    assert reconnect_with(nora, for_nora) == 200
    assert (reconnected, signed_up) == (["nora"], [])


def test_check_is_limited_per_connect(tmp_path, any_agent_passes):
    client = TestClient(build_host(Accounts(tmp_path / "accounts.sqlite"), SESSIONS, {}, None, None, None, URL,
                                   web_dist=tmp_path / "none"), base_url=URL)
    connect_id = client.post("/api/connect/keys", json={"url": AGENT}).json()["connect_id"]
    statuses = [client.post("/api/connect/check", json={"connect_id": connect_id}).status_code for _ in range(6)]
    assert statuses == [200] * 5 + [429]


def test_a_connected_runtime_takes_the_current_name_and_address_from_the_card(tmp_path, monkeypatch):
    from representative.connected import runtime as runtime_module
    provisioner, state = connected_account(tmp_path)
    credentials = json.loads((state / "credentials.json").read_text())

    async def renamed(url):
        return {"url": url, "rpc_url": f"{url}/a2a/v2", "name": "Nora's new agent", "chat": True}

    monkeypatch.setattr(runtime_module, "read_card", renamed)
    agent = asyncio.run(runtime_module.current_agent(state, credentials))
    assert (agent["name"], agent["rpc_url"]) == ("Nora's new agent", f"{AGENT}/a2a/v2")
    assert json.loads((state / "credentials.json").read_text())["agent"] == agent

    async def unreachable(url):
        raise ConnectError("No agent at that address")

    monkeypatch.setattr(runtime_module, "read_card", unreachable)
    saved = json.loads((state / "credentials.json").read_text())
    assert asyncio.run(runtime_module.current_agent(state, saved)) == agent


@pytest.mark.parametrize("cancel_first", [False, True])
def test_overlapping_chat_retries_use_one_real_sdk_executor_and_reply(tmp_path, monkeypatch, cancel_first):
    monkeypatch.setattr(relay_module, "POLL_SECONDS", 0.01)
    async def scenario():
        started, release = asyncio.Event(), asyncio.Event()
        calls = []
        async def model(messages):
            calls.append(messages)
            started.set()
            await release.wait()
            return f"Simulated reply {len(calls)}"
        transport = Recording(text_agent(tmp_path, model=model))
        relay = ChatRelay(tmp_path, connected(), CHAT, transport)
        first = asyncio.create_task(relay.reply("What is my schedule?", "parallel-chat-01"))
        await asyncio.wait_for(started.wait(), 2)
        second = asyncio.create_task(relay.reply("What is my schedule?", "parallel-chat-01"))
        await asyncio.sleep(0)
        if cancel_first:
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
        release.set()
        result = await asyncio.wait_for(second, 2)
        if not cancel_first:
            assert await first == result
        assert result["text"] == "Simulated reply 1" and len(calls) == 1
        assert [json.loads(r.content)["method"] for r in transport.requests].count("SendMessage") == 1
        assert len([e for e in relay.transcript() if e["role"] == "representative"]) == 1
        restarted = ChatRelay(tmp_path, connected(), CHAT, transport)
        assert await restarted.reply("What is my schedule?", "parallel-chat-01") == result
        assert len(calls) == 1
        await relay.close()
        await restarted.close()
    asyncio.run(scenario())


def test_runtime_close_stops_chat_polling_and_restart_uses_saved_real_sdk_task(tmp_path, monkeypatch):
    monkeypatch.setattr(relay_module, "POLL_SECONDS", 0.01)
    async def scenario():
        started, release = asyncio.Event(), asyncio.Event()
        calls = []
        async def model(messages):
            calls.append(messages)
            started.set()
            await release.wait()
            return "Simulated answer"
        transport = Recording(text_agent(tmp_path, model=model))
        relay = ChatRelay(tmp_path, connected(), CHAT, transport)
        pending = asyncio.create_task(relay.reply("What is my schedule?", "restart-chat-01"))
        await started.wait()
        while not relay._tasks():
            await asyncio.sleep(0.01)
        await relay.close()
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert not relay._operations
        release.set()
        restarted = ChatRelay(tmp_path, connected(), CHAT, transport)
        assert (await restarted.reply("What is my schedule?", "restart-chat-01"))["text"] == "Simulated answer"
        assert len(calls) == 1
        assert [json.loads(r.content)["method"] for r in transport.requests].count("SendMessage") == 1
        await restarted.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("replacement", ["reconnect", "switch_to_hosted"])
def test_replacement_refresh_retries_all_groups_after_partial_failure_and_service_restart(tmp_path, replacement):
    from representative.agent.context_changes import PlanningRefresh
    class Recovering(Coordinator):
        def __init__(self):
            super().__init__()
            self.fail_home = True
            self.fail_second = True
        async def home(self):
            if self.fail_home:
                self.fail_home = False
                raise httpx.ReadError("simulated home read failure")
            return {"groups": [{"id": name, "state": state, "current_proposal_id": f"{name}-v1", "left": left}
                               for name, state, left in (("g1", "Evaluating", False), ("g2", "AwaitingOwners", False),
                                  ("g3", "Revising", False), ("agreed", "Agreed", False),
                                  ("closed", "Closed", False), ("left", "Evaluating", True))]}
        async def context_changed(self, message):
            self.notices.append(message)
            if message["group_id"] == "g2" and self.fail_second:
                self.fail_second = False
                raise httpx.ReadError("simulated halfway failure")
            return {"reevaluating": True, "group_title": message["group_id"]}
    async def scenario():
        provisioner, state = connected_account(tmp_path, JOINED)
        coordinator = Recovering()
        opened = []
        service = service_for(provisioner, tmp_path, opened, coordinator)
        mutate = provisioner.reconnect if replacement == "reconnect" else provisioner.add_hosted
        def guarded(*args):
            assert PlanningRefresh(state, coordinator).intent()["generation"]
            return mutate(*args)
        setattr(provisioner, "reconnect" if replacement == "reconnect" else "add_hosted", guarded)
        if replacement == "reconnect":
            await service.reconnect("nora", connected("http://new-agent.test"))
        else:
            await service.switch_to_hosted("nora")
        assert service.runtimes["nora"] is opened[0]
        assert PlanningRefresh(state, coordinator).intent()
        await service.runtimes["nora"].resend_and_poll()
        assert [m["group_id"] for m in coordinator.notices] == ["g1", "g2", "g3"]
        saved = PlanningRefresh(state, coordinator).intent()
        assert set(saved["delivered"]) == {"g1", "g3"} and set(saved["pending"]) == {"g2"}
        failed = coordinator.notices[1]
        restarted = service_for(provisioner, tmp_path, [], coordinator)
        await restarted.start_runtime("nora")
        await restarted.runtimes["nora"].resend_and_poll()
        assert coordinator.notices[-1] == failed
        assert [m["group_id"] for m in coordinator.notices] == ["g1", "g2", "g3", "g2"]
        assert PlanningRefresh(state, coordinator).intent() == {}
    asyncio.run(scenario())


def test_replacement_refresh_replays_lost_ack_without_rechecking_its_advanced_proposal(tmp_path):
    from representative.agent.context_changes import PlanningRefresh
    class LostAck(Coordinator):
        version = 1
        async def home(self):
            return {"groups": [{"id": "g1", "state": "Evaluating", "current_proposal_id": f"g1-v{self.version}"}]}
        async def context_changed(self, message):
            self.notices.append(message)
            if len(self.notices) == 1:
                self.version += 1
                raise httpx.ReadError("simulated lost reply after applying notice")
            assert message == self.notices[0]
            return {"reevaluating": False}
    async def scenario():
        coordinator = LostAck()
        refresh = PlanningRefresh(tmp_path, coordinator)
        refresh.begin()
        await refresh.resume()
        assert coordinator.version == 2 and refresh.intent()["pending"]["g1"]["proposal_id"] == "g1-v1"
        await PlanningRefresh(tmp_path, coordinator).resume()
        assert coordinator.version == 2 and len(coordinator.notices) == 2
        assert refresh.intent() == {}
    asyncio.run(scenario())


def test_failed_replacement_restores_previous_refresh_intent_and_notices(tmp_path):
    from representative.agent.context_changes import PlanningRefresh
    provisioner, state = connected_account(tmp_path)
    coordinator = Coordinator()
    refresh = PlanningRefresh(state, coordinator)
    refresh.begin()
    previous = refresh.intent()
    previous["pending"] = {"g1": {"message_id": "existing-notice"}}
    (state / "planning_refresh.json").write_text(json.dumps(previous))
    service = service_for(provisioner, tmp_path, [RuntimeError("simulated open failure")], coordinator)
    with pytest.raises(RuntimeError):
        asyncio.run(service.reconnect("nora", connected("http://new-agent.test")))
    assert refresh.intent() == previous


@pytest.mark.parametrize("replacement", ["reconnect", "switch_to_hosted"])
def test_refresh_intent_recovers_a_crash_after_provisioning_before_runtime_replacement(tmp_path, replacement):
    from representative.agent.context_changes import PlanningRefresh
    async def scenario():
        provisioner, state = connected_account(tmp_path, JOINED)
        coordinator = Coordinator()
        service = service_for(provisioner, tmp_path, [], coordinator)
        async def interrupted(runtime):
            raise RuntimeError("simulated stop before serving replacement")
        service._replace = interrupted
        with pytest.raises(RuntimeError):
            if replacement == "reconnect":
                await service.reconnect("nora", connected("http://new-agent.test"))
            else:
                await service.switch_to_hosted("nora")
        assert PlanningRefresh(state, coordinator).intent()
        restarted = service_for(provisioner, tmp_path, [], coordinator)
        await restarted.start_runtime("nora")
        await restarted.runtimes["nora"].resend_and_poll()
        assert [m["group_id"] for m in coordinator.notices] == ["g1"]
        assert PlanningRefresh(state, coordinator).intent() == {}
    asyncio.run(scenario())


def test_slow_refresh_does_not_delay_another_owners_resend_step(tmp_path):
    from representative.agent.context_changes import PlanningRefresh
    async def scenario():
        provisioner, state = connected_account(tmp_path)
        service = service_for(provisioner, tmp_path, [])
        entered, release, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()
        class Slow(Coordinator):
            async def home(self):
                entered.set()
                await release.wait()
                return {"groups": []}
        async def nothing():
            pass
        async def quick():
            finished.set()
        (state.parent / "omar").mkdir()
        service._serve(SimpleNamespace(owner_id="nora", a2a_app=None, coordinator=Slow(), resend_and_poll=nothing))
        service._serve(SimpleNamespace(owner_id="omar", a2a_app=None, coordinator=Coordinator(), resend_and_poll=quick))
        PlanningRefresh(state, service.runtimes["nora"].coordinator).begin()
        slow = asyncio.create_task(service.runtimes["nora"].resend_and_poll())
        await entered.wait()
        await asyncio.wait_for(service.runtimes["omar"].resend_and_poll(), 1)
        assert finished.is_set()
        release.set()
        await slow
    asyncio.run(scenario())
