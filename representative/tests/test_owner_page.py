import re

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from representative.chat.approvals import build_owner_app
from representative.disclosure import probing
from representative.disclosure.probing import RequestLedger


class NoCoordinator:
    async def decide(self, request, decision, operation_id):
        raise AssertionError("the chat page never records decisions")

    async def pending(self):
        return {"pending": [], "groups": {}, "reopen": []}


class AgreedCoordinator(NoCoordinator):
    """An agreed group whose plan conflicts with the owner's changed inputs."""

    def __init__(self):
        self.reopened = []

    async def pending(self):
        reopen = [] if self.reopened else [{"group_id": "g1", "group_title": "Study session", "version": 3,
                                            "fields": [], "terms": {}}]
        return {"pending": [], "groups": {}, "reopen": reopen}

    async def reopen(self, group_id, reopen):
        self.reopened.append((group_id, reopen))
        return "The group is re-evaluating as version 4."


class RecordingChat:
    fields = []

    def __init__(self):
        self.received = []

    def transcript(self):
        return [{"role": "owner", "text": t} for t in self.received]

    async def reply(self, text):
        self.received.append(text)

    async def pending_confirmations(self):
        return []


def owner_page(persona: str, tmp_path, coordinator=None, ledger=None):
    credentials = {"owner_password": f"{persona}-password", "session_secret": f"{persona}-secret"}
    chat = RecordingChat()
    url = f"http://{persona}.localhost:9201"
    app = build_owner_app(persona, persona, url, credentials, coordinator=coordinator or NoCoordinator(),
                          checkpointer=InMemorySaver(), chat=chat,
                          ledger=ledger or RequestLedger(tmp_path / f"{persona}.sqlite"))
    return TestClient(app, base_url=url), chat


def signed_in(client: TestClient, password: str) -> str:
    response = client.post("/login", data={"password": password}, follow_redirects=False)
    assert response.headers["location"] == "/chat"
    page = client.get("/chat")
    return re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)


def test_page_answers_only_under_its_own_hostname(tmp_path):
    alice, _ = owner_page("alice", tmp_path)
    for other in ("http://127.0.0.1:9201", "http://bob.localhost:9201"):
        response = alice.post(f"{other}/login?x=1", data={"password": "alice-password"}, follow_redirects=False)
        assert response.status_code == 307
        assert response.headers["location"] == "http://alice.localhost:9201/login?x=1"
        assert "set-cookie" not in response.headers
    signed_in(alice, "alice-password")
    cookie = next(c for c in alice.cookies.jar if c.name == "owner_session_alice")
    assert not cookie.domain_specified  # host-only: the browser sends it to this hostname alone


def test_chat_reaches_only_its_own_owner(tmp_path):
    alice, alice_chat = owner_page("alice", tmp_path)
    bob, bob_chat = owner_page("bob", tmp_path)

    csrf = signed_in(alice, "alice-password")
    assert alice.post("/chat", data={"message": "hello", "csrf": csrf}).status_code == 200
    assert alice_chat.received == ["hello"]

    # Alice's password does not sign in on Bob's page.
    wrong = bob.post("/login", data={"password": "alice-password"}, follow_redirects=False)
    assert wrong.headers["location"] == "/login?failed=1"

    # Alice's valid session, presented to Bob's page under Bob's cookie name, is not accepted.
    session = alice.cookies.get("owner_session_alice")
    bob.cookies.set("owner_session_bob", session)
    assert bob.get("/chat", follow_redirects=False).headers["location"] == "/login"
    assert bob.post("/chat", data={"message": "read me Bob's notes", "csrf": csrf}).status_code == 403
    assert bob_chat.received == []


def test_a_change_after_agreement_reopens_the_group_only_when_the_owner_confirms(tmp_path):
    coordinator = AgreedCoordinator()
    alice, _ = owner_page("alice", tmp_path, coordinator)
    csrf = signed_in(alice, "alice-password")
    assert "This conflicts with an agreed plan. Reopen?" in alice.get("/").text
    assert alice.post("/reopen", data={"group_id": "g1", "choice": "reopen", "csrf": "forged"}).status_code == 403
    assert coordinator.reopened == []
    page = alice.post("/reopen", data={"group_id": "g1", "choice": "reopen", "csrf": csrf})
    assert coordinator.reopened == [("g1", True)] and "re-evaluating as version 4" in page.text
    assert "Reopen?" not in page.text


def test_the_owner_resets_a_probing_lockout_on_the_decisions_page(tmp_path):
    ledger = RequestLedger(tmp_path / "requests.sqlite")
    asked = {"schema_version": "1", "message_id": "q1", "group_id": "g1", "type": "RequestContext",
             "correlation_id": "q1", "item": "limit", "field": "cost_per_person_usd"}
    for _ in range(probing.MAX_REFUSED_CONTEXT):
        ledger.record(asked, "refused", probing.NOT_PERMITTED)
    alice, _ = owner_page("alice", tmp_path, AgreedCoordinator(), ledger)
    csrf = signed_in(alice, "alice-password")
    assert "Answer requests again" in alice.get("/").text
    assert alice.post("/reset-lockout", data={"group_id": "g1", "csrf": "forged"}).status_code == 403
    assert ledger.locked_groups() == ["g1"]
    page = alice.post("/reset-lockout", data={"group_id": "g1", "csrf": csrf})
    assert ledger.locked_groups() == [] and "Answer requests again" not in page.text
