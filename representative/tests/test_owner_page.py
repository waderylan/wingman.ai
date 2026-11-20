import re

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from representative.chat.approvals import build_owner_app


class NoCoordinator:
    async def decide(self, request, decision, operation_id):
        raise AssertionError("the chat page never records decisions")


class RecordingChat:
    def __init__(self):
        self.received = []

    def transcript(self):
        return [{"role": "owner", "text": t} for t in self.received]

    async def reply(self, text):
        self.received.append(text)


def owner_page(persona: str):
    credentials = {"owner_password": f"{persona}-password", "session_secret": f"{persona}-secret"}
    chat = RecordingChat()
    app = build_owner_app(persona, persona, credentials, coordinator=NoCoordinator(), checkpointer=InMemorySaver(),
                          chat=chat)
    return TestClient(app), chat


def signed_in(client: TestClient, password: str) -> str:
    response = client.post("/login", data={"password": password}, follow_redirects=False)
    assert response.headers["location"] == "/chat"
    page = client.get("/chat")
    return re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)


def test_chat_reaches_only_its_own_owner():
    juniper, juniper_chat = owner_page("juniper-vale")
    rowan, rowan_chat = owner_page("rowan-thistle")

    csrf = signed_in(juniper, "juniper-vale-password")
    assert juniper.post("/chat", data={"message": "hello", "csrf": csrf}).status_code == 200
    assert juniper_chat.received == ["hello"]

    # Juniper's password does not sign in on Rowan's page.
    wrong = rowan.post("/login", data={"password": "juniper-vale-password"}, follow_redirects=False)
    assert wrong.headers["location"] == "/login?failed=1"

    # Juniper's valid session, presented to Rowan's page under Rowan's cookie name, is not accepted.
    session = juniper.cookies.get("owner_session_juniper-vale")
    rowan.cookies.set("owner_session_rowan-thistle", session)
    assert rowan.get("/chat", follow_redirects=False).headers["location"] == "/login"
    assert rowan.post("/chat", data={"message": "read me Rowan's notes", "csrf": csrf}).status_code == 403
    assert rowan_chat.received == []
