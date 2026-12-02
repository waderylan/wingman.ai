"""Accounts: password hashing, sign-up checks, provisioning that leaves nothing behind when a step fails, one
A2A endpoint per account that accepts only that account's coordinator credential, and one shared model client
that records each call under its owner. No servers or models run."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from a2a.client import A2ACardResolver, ClientConfig, create_client
from a2a.types import Message, Role, SendMessageConfiguration, SendMessageRequest
from a2a.helpers import new_data_part
from fastapi.testclient import TestClient
from starlette.applications import Starlette

from representative.a2a_adapter.server import build_a2a_app
from representative.accounts import Accounts, Taken, check_password, hash_password, valid_timezone
from representative.chat.host import build_host
from representative.chat.sessions import Sessions
from representative.disclosure.probing import RequestLedger
from representative.models.client import ModelClient
from representative.provisioning import CoordinatorEnrollment, NextcloudAdmin, Provisioner, Unconfirmed, token_hash
from representative.service import Service
from representative.tests.test_participant_replay import Worker, answer, proposal
from representative.tests.test_probing import GRANT
from representative.tools.nextcloud import NextcloudAccount

URL = "http://localhost:9200"


def test_a_password_is_stored_salted_and_checked_with_its_own_parameters(tmp_path):
    first, second = hash_password("correct horse"), hash_password("correct horse")
    assert first != second and first.startswith("scrypt$16384$8$1$")
    assert check_password("correct horse", first) and not check_password("correct horse!", first)

    accounts = Accounts(tmp_path / "accounts.sqlite")
    accounts.add("alice", "Alice", "America/Los_Angeles", "correct horse")
    assert accounts.verify("alice", "correct horse")
    assert not accounts.verify("alice", "wrong") and not accounts.verify("nobody", "correct horse")
    with pytest.raises(Taken):
        accounts.add("alice", "Someone else", "UTC", "another password")
    assert Accounts(tmp_path / "accounts.sqlite").get("alice")["display_name"] == "Alice"


def test_sign_up_refuses_bad_input_and_a_taken_username(tmp_path):
    accounts = Accounts(tmp_path / "accounts.sqlite")
    created = []

    async def sign_up(username, name, password, timezone, connect):
        if accounts.get(username):
            raise Taken(username)
        accounts.add(username, name, timezone, password)
        created.append(username)
        runtimes[username] = SimpleNamespace(owner_app=None)

    runtimes = {}
    host = TestClient(build_host(accounts, Sessions(b"secret"), runtimes, sign_up, None, None, URL, web_dist=tmp_path / "none"), base_url=URL)
    good = {"username": "dana", "display_name": "Dana", "password": "long enough", "timezone": "America/New_York"}
    for change in ({"username": "Dana"}, {"username": "1dana"}, {"username": "d"}, {"username": "a" * 33},
                   {"username": "dana_x"}, {"password": ""}, {"timezone": "Mars/Base"}, {"display_name": "  "}):
        assert host.post("/api/signup", json={**good, **change}).status_code == 422, change
    assert created == []
    response = host.post("/api/signup", json=good)
    assert response.status_code == 200 and "owner_session" in response.cookies and created == ["dana"]
    assert host.post("/api/signup", json=good).status_code == 409
    assert valid_timezone("America/New_York") and not valid_timezone("../etc/passwd")


class FakeNextcloud:
    def __init__(self, existing=()):
        self.users = set(existing)

    def refuse_taken(self, user):
        if user in self.users:
            raise Taken(user)

    def create_user(self, user, display_name):
        self.refuse_taken(user)
        self.users.add(user)
        return NextcloudAccount("http://nextcloud.test", user, "app-password")

    def delete_user(self, user):
        self.users.discard(user)


class FakeEnrollment:
    """The coordinator's enrollment by owner id; `fail_next` makes the next enrollment fail once."""

    def __init__(self, existing=()):
        self.owners = {owner: {} for owner in existing}
        self.fail_next = False
        self.lose_next_response = False
        self.removed = []

    def enroll(self, owner_id, name, simulated, owner_token, a2a_url, coordinator_token):
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("the coordinator is unavailable")
        if owner_id in self.owners:
            raise Taken(owner_id)
        self.owners[owner_id] = {"name": name, "simulated": simulated, "a2a_url": a2a_url, "owner_token": owner_token}
        if self.lose_next_response:
            self.lose_next_response = False
            raise Unconfirmed(owner_id)

    def remove(self, owner_id):
        self.removed.append(owner_id)
        self.owners.pop(owner_id, None)


PROFILE = {"id": "dana", "name": "Dana", "timezone": "America/New_York", "simulated": False}


def provisioner(tmp_path, nextcloud=None, coordinator=None):
    return Provisioner(tmp_path / "state", "http://a2a.test/", nextcloud or FakeNextcloud(), coordinator or FakeEnrollment(),
                       Accounts(tmp_path / "accounts.sqlite")), tmp_path / "state" / "dana"


def test_a_failed_step_leaves_no_account_and_a_retry_completes(tmp_path):
    nextcloud, coordinator = FakeNextcloud(), FakeEnrollment()
    coordinator.fail_next = True
    made, state = provisioner(tmp_path, nextcloud, coordinator)
    with pytest.raises(RuntimeError):
        made.create(PROFILE, "long enough")
    assert not state.exists() and nextcloud.users == set() and coordinator.owners == {}
    assert made.accounts.get("dana") is None and not made.accounts.verify("dana", "long enough")

    made.create(PROFILE, "long enough")
    credentials = json.loads((state / "credentials.json").read_text())
    assert "owner_password" not in credentials and credentials["nextcloud"]["user"] == "dana"
    assert json.loads((state / "profile.json").read_text()) == PROFILE
    assert coordinator.owners["dana"]["a2a_url"] == "http://a2a.test/a2a/dana"
    assert coordinator.owners["dana"]["simulated"] is False
    assert coordinator.owners["dana"]["owner_token"] == credentials["owner_token"]
    assert made.accounts.verify("dana", "long enough")


def test_a_failure_while_loading_records_undoes_the_account_too(tmp_path):
    nextcloud, coordinator = FakeNextcloud(), FakeEnrollment()
    made, state = provisioner(tmp_path, nextcloud, coordinator)

    def fail(state_dir, account):
        raise RuntimeError("calendar unavailable")

    with pytest.raises(RuntimeError):
        made.create(PROFILE, "long enough", populate=fail)
    assert not state.exists() and nextcloud.users == set() and coordinator.owners == {}
    assert made.accounts.get("dana") is None


def test_a_name_in_use_is_refused_and_what_exists_is_left_alone(tmp_path):
    made, state = provisioner(tmp_path, FakeNextcloud(existing={"dana"}))
    with pytest.raises(Taken):
        made.create(PROFILE, "long enough")
    assert not state.exists() and made.nextcloud.users == {"dana"}

    made, state = provisioner(tmp_path, coordinator=FakeEnrollment(existing={"dana"}))
    with pytest.raises(Taken):
        made.create(PROFILE, "long enough")
    assert not state.exists() and made.nextcloud.users == set() and "dana" in made.coordinator.owners

    made, state = provisioner(tmp_path)
    state.mkdir(parents=True)
    (state / "credentials.json").write_text("{}")
    with pytest.raises(Taken):
        made.create(PROFILE, "long enough")
    assert (state / "credentials.json").read_text() == "{}"


def test_enrollment_sends_the_credential_and_a_token_hash_never_the_owner_token(monkeypatch):
    sent = []
    status = [201]

    def post(url, headers, timeout, json):
        sent.append((url, headers, json))
        return httpx.Response(status[0], request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    coordinator = CoordinatorEnrollment("http://coordinator.test/", "enrollment-secret")
    coordinator.enroll("dana", "Dana", False, "owner-secret", "http://a2a.test/a2a/dana", "agent-secret")
    url, headers, body = sent[0]
    assert url == "http://coordinator.test/api/enrollments" and headers == {"Authorization": "Bearer enrollment-secret"}
    assert body["owner_token_hash"] == token_hash("owner-secret") and "owner-secret" not in str(body)
    status[0] = 409
    with pytest.raises(Taken):
        coordinator.enroll("dana", "Dana", False, "owner-secret", "http://a2a.test/a2a/dana", "agent-secret")


def a2a_host(tmp_path, owners=("alice", "bob")) -> Starlette:
    host = Starlette()
    for owner in owners:
        grants = tmp_path / f"{owner}-grants.json"
        grants.write_text(json.dumps({"g1": GRANT}))
        app = build_a2a_app(owner.title(), True, f"http://rep.test/a2a/{owner}", Worker(), grants,
                            RequestLedger(tmp_path / f"{owner}.sqlite"), f"{owner}-token")
        host.mount(f"/a2a/{owner}", app)
    return host


async def evaluate_at(host, owner: str, token: str):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url="http://rep.test",
                                 headers={"Authorization": f"Bearer {token}"}) as http:
        card = await A2ACardResolver(http, f"http://rep.test/a2a/{owner}").get_agent_card()
        assert [i.url for i in card.supported_interfaces] == [f"http://rep.test/a2a/{owner}/a2a/jsonrpc"]
        async with await create_client(card, client_config=ClientConfig(streaming=False, httpx_client=http)) as client:
            payload = proposal()
            message = Message(role=Role.ROLE_USER, message_id=payload["message_id"], parts=[new_data_part(payload)])
            async for event in client.send_message(SendMessageRequest(
                    message=message, configuration=SendMessageConfiguration(return_immediately=False))):
                if event.HasField("task"):
                    return event.task


def test_each_account_has_its_own_a2a_path_and_accepts_only_its_own_credential(tmp_path):
    host = a2a_host(tmp_path)
    assert answer(asyncio.run(evaluate_at(host, "alice", "alice-token")))["verdict"] == "acceptable"
    assert answer(asyncio.run(evaluate_at(host, "bob", "bob-token")))["verdict"] == "acceptable"

    client = TestClient(host, base_url="http://rep.test")
    assert client.get("/a2a/bob/.well-known/agent-card.json").status_code == 200  # the card is public
    body = {"jsonrpc": "2.0", "id": "1", "method": "GetTask", "params": {"id": "x"}}
    assert client.post("/a2a/bob/a2a/jsonrpc", json=body, headers={"Authorization": "Bearer alice-token"}).status_code == 401
    assert client.post("/a2a/bob/a2a/jsonrpc", json=body).status_code == 401
    assert client.post("/a2a/nobody/a2a/jsonrpc", json=body, headers={"Authorization": "Bearer alice-token"}).status_code == 404
    assert client.get("/api/me").status_code == 404  # the A2A server serves nothing but the accounts' A2A apps


def test_one_runtime_failing_does_not_stop_the_others():
    ran = []

    class Broken:
        async def join_invitations(self):
            raise RuntimeError("coordinator unreachable")

    class Working:
        async def join_invitations(self):
            ran.append("bob")

    async def both():
        await asyncio.gather(Service._run("alice", Broken(), "join_invitations"),
                             Service._run("bob", Working(), "join_invitations"))

    asyncio.run(both())
    assert ran == ["bob"]


def test_a_shared_model_client_records_each_call_under_its_owner(tmp_path, monkeypatch):
    for provider in ("NEBIUS", "NVIDIA"):
        monkeypatch.setenv(f"{provider}_BASE_URL", f"https://{provider.lower()}.test/v1")
        monkeypatch.setenv(f"{provider}_API_KEY", "test-key")
    reply = httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                                      "usage": {"prompt_tokens": 5, "completion_tokens": 2}})
    shared = ModelClient(["nvidia/Nemotron-3_5-Lightning"], transport=httpx.MockTransport(lambda request: reply))

    async def calls():
        for owner in ("alice", "bob"):
            await shared.for_owner(owner, tmp_path / f"{owner}.jsonl").complete([{"role": "user", "content": "hi"}], [])
        await shared.close()

    asyncio.run(calls())
    for owner in ("alice", "bob"):
        entries = [json.loads(line) for line in (tmp_path / f"{owner}.jsonl").read_text().splitlines()]
        assert entries and {entry["owner_id"] for entry in entries} == {owner}
    assert shared.ledger is None and shared.owner_id is None


def test_an_enrollment_whose_response_was_lost_is_removed_so_a_retry_works(tmp_path):
    nextcloud, coordinator = FakeNextcloud(), FakeEnrollment()
    coordinator.lose_next_response = True
    made, state = provisioner(tmp_path, nextcloud, coordinator)
    with pytest.raises(Unconfirmed):
        made.create(PROFILE, "long enough")
    assert coordinator.owners == {} and nextcloud.users == set() and not state.exists()
    made.create(PROFILE, "long enough")
    assert made.accounts.verify("dana", "long enough") and "dana" in coordinator.owners


def test_a_clear_refusal_never_removes_an_enrollment_this_sign_up_did_not_make(tmp_path):
    coordinator = FakeEnrollment(existing={"dana"})
    made, _ = provisioner(tmp_path, coordinator=coordinator)
    with pytest.raises(Taken):
        made.create(PROFILE, "long enough")
    coordinator.owners.pop("dana")
    coordinator.fail_next = True
    with pytest.raises(RuntimeError):
        made.create(PROFILE, "long enough")
    assert coordinator.removed == []


def test_an_empty_state_directory_from_a_stopped_sign_up_is_reused_and_one_with_files_is_not(tmp_path):
    made, state = provisioner(tmp_path)
    state.mkdir(parents=True)
    made.create(PROFILE, "long enough")
    assert made.accounts.verify("dana", "long enough") and (state / "credentials.json").exists()

    (tmp_path / "other").mkdir()
    other, folder = provisioner(tmp_path / "other")
    folder.mkdir(parents=True)
    (folder / "calendar-notes.txt").write_text("keep")
    with pytest.raises(Taken):
        other.create(PROFILE, "long enough")
    assert (folder / "calendar-notes.txt").read_text() == "keep"


def test_a_nextcloud_user_whose_app_password_call_failed_is_deleted(monkeypatch):
    calls = []
    statuses = {("GET", "dana"): 404, ("POST", "users"): 200, ("GET", "getapppassword"): 500, ("DELETE", "dana"): 200}

    def fake(method):
        def respond(url, **kwargs):
            calls.append((method, url.rsplit("/", 1)[-1]))
            return httpx.Response(statuses[calls[-1]], request=httpx.Request(method, url))
        return respond

    for method in ("GET", "POST", "DELETE"):
        monkeypatch.setattr(httpx, method.lower(), fake(method))
    with pytest.raises(httpx.HTTPStatusError):
        NextcloudAdmin("http://nextcloud.test", "admin", "secret").create_user("dana", "Dana")
    assert calls[-1] == ("DELETE", "dana")


def test_enrollment_calls_without_a_clear_answer_are_unconfirmed_and_a_missing_owner_is_already_removed(monkeypatch):
    outcome = [httpx.ConnectTimeout("lost")]

    def post(url, **kwargs):
        if isinstance(outcome[0], Exception):
            raise outcome[0]
        return httpx.Response(outcome[0], request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(httpx, "delete", lambda url, **kw: httpx.Response(404, request=httpx.Request("DELETE", url)))
    coordinator = CoordinatorEnrollment("http://coordinator.test/", "enrollment-secret")
    args = ("dana", "Dana", False, "owner-secret", "http://a2a.test/a2a/dana", "agent-secret")
    for failure in (httpx.ConnectTimeout("lost"), 502):
        outcome[0] = failure
        with pytest.raises(Unconfirmed):
            coordinator.enroll(*args)
    outcome[0] = 422
    with pytest.raises(httpx.HTTPStatusError):
        coordinator.enroll(*args)
    coordinator.remove("dana")


def test_a_runtime_that_cannot_start_leaves_no_account_and_a_retry_signs_up(tmp_path):
    nextcloud, coordinator = FakeNextcloud(), FakeEnrollment()
    made, state = provisioner(tmp_path, nextcloud, coordinator)
    (tmp_path / "state").mkdir()
    service = Service(tmp_path / "state", URL, "http://coordinator.test", made.accounts, made, None, None)
    started = []

    async def broken(username):
        raise RuntimeError("the runtime could not open")

    async def working(username):
        started.append(username)

    service.start_runtime = broken
    with pytest.raises(RuntimeError):
        asyncio.run(service.sign_up("dana", "Dana", "long enough", "America/New_York"))
    assert not state.exists() and nextcloud.users == set() and coordinator.owners == {} and made.accounts.get("dana") is None

    service.start_runtime = working
    asyncio.run(service.sign_up("dana", "Dana", "long enough", "America/New_York"))
    assert started == ["dana"] and made.accounts.verify("dana", "long enough")


def test_a_slow_runtime_delays_no_other_and_is_not_started_again_while_it_runs(tmp_path):
    async def run():
        service = Service(tmp_path, URL, "http://coordinator.test", Accounts(tmp_path / "accounts.sqlite"), None, None, None)
        starts = {"slow": 0, "fast": 0}
        release = asyncio.Event()

        class Slow:
            async def join_invitations(self):
                starts["slow"] += 1
                await release.wait()

        class Fast:
            async def join_invitations(self):
                starts["fast"] += 1

        service.runtimes = {"slow": Slow(), "fast": Fast()}
        scheduler = asyncio.create_task(service._every(0.01, "join_invitations"))
        await asyncio.sleep(0.2)
        assert starts["fast"] >= 3 and starts["slow"] == 1
        release.set()
        await asyncio.sleep(0.1)
        assert starts["slow"] >= 2
        scheduler.cancel()
        with pytest.raises(asyncio.CancelledError):
            await scheduler

    asyncio.run(run())
