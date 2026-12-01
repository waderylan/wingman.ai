"""Two bearer keys reach two separate handlers on one URL; each is refused on the other's work."""

import json
import sys
from pathlib import Path

import pytest
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main

GROUPS_KEY, CHAT_KEY = "groups-key-secret", "chat-key-secret"
RPC = "/a2a/jsonrpc"
TASK_NOT_FOUND = -32001


class FakeModel(BaseLlm):
    model: str = "controlled-simulated-model"

    async def generate_content_async(self, llm_request, stream=False):
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text="You are free on Friday.")]))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("NEBIUS_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("NEBIUS_API_KEY", "unused")
    (tmp_path / "profile.json").write_text(json.dumps({"name": "Dave", "timezone": "UTC"}))
    (tmp_path / "preferences.json").write_text(json.dumps({"revision": 1, "preferences": []}))
    (tmp_path / "calendar.ics").write_text("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n")
    (tmp_path / "grants.json").write_text("{}")
    (tmp_path / "credentials.json").write_text(json.dumps({"coordinator_token": GROUPS_KEY, "chat_token": CHAT_KEY}))
    config = {"data_dir": str(tmp_path), "a2a": {"public_url": "http://127.0.0.1:9104"},
              "model": {"name": "openai/test", "base_url_env": "NEBIUS_BASE_URL", "key_env": "NEBIUS_API_KEY"}}
    monkeypatch.setattr(main, "build_model", lambda model_config: FakeModel())
    with TestClient(main.build_app(config)) as client:
        yield client


def rpc(client, key, method, params):
    headers = {"A2A-Version": "1.0", **({"Authorization": f"Bearer {key}"} if key else {})}
    return client.post(RPC, headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})


def send(client, key, part):
    response = rpc(client, key, "SendMessage", {"message": {"messageId": "m1", "role": "ROLE_USER", "parts": [part]}})
    return response.json()["result"]["task"]


def test_agent_card_is_public_and_lists_text_input(client):
    card = client.get("/.well-known/agent-card.json")
    assert card.status_code == 200
    assert "text/plain" in card.json()["defaultInputModes"]
    assert {"evaluate-proposal", "chat"} <= {skill["id"] for skill in card.json()["skills"]}


@pytest.mark.parametrize("key", [None, "wrong-key", GROUPS_KEY[:-1]])
def test_other_keys_are_unauthorized(client, key):
    assert rpc(client, key, "GetTask", {"id": "nope"}).status_code == 401


@pytest.mark.parametrize("key", [GROUPS_KEY, CHAT_KEY])
def test_valid_keys_get_task_not_found_for_unknown_task(client, key):
    response = rpc(client, key, "GetTask", {"id": "nope"})
    assert response.json()["error"]["code"] == TASK_NOT_FOUND


def test_chat_key_cannot_evaluate(client):
    task = send(client, CHAT_KEY, {"data": {"type": "EvaluateProposal"}})
    assert task["status"]["state"] == "TASK_STATE_REJECTED"


def test_groups_key_cannot_chat(client):
    task = send(client, GROUPS_KEY, {"text": "What is on my calendar?"})
    assert task["status"]["state"] == "TASK_STATE_REJECTED"


def test_chat_replies_with_one_text_artifact_hidden_from_the_groups_key(client):
    task = send(client, CHAT_KEY, {"text": "Am I free on Friday?"})
    assert task["status"]["state"] == "TASK_STATE_COMPLETED"
    assert [part["text"] for part in task["artifacts"][0]["parts"]] == ["You are free on Friday."]
    assert rpc(client, GROUPS_KEY, "GetTask", {"id": task["id"]}).json()["error"]["code"] == TASK_NOT_FOUND
    assert rpc(client, CHAT_KEY, "GetTask", {"id": task["id"]}).json()["result"]["id"] == task["id"]
