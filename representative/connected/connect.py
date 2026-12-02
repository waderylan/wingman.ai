"""Connecting a person's own A2A agent (spec section 5): reading its Agent Card, issuing its keys, and Check.

The address must pass the enrollment URL rules and the card's interfaces must sit under it. The keys are the
owner token (never shown), the groups key (the coordinator token) and, when the card lists text input, the chat
key. Check sends three GetTask calls for a task id that does not exist, so none reaches the agent's model: a
random wrong key must be refused with 401, and the groups key and chat key must each be accepted, which shows as
"task not found". It then sends one sample plan check on the groups key and needs a verdict back, which an agent
holding the chat key there cannot give. Nothing from the agent's reply is shown or stored. A pending connect lives in memory for 30 minutes; nothing is written until sign-up or reconnect.
A connect belongs to the flow that started it: one started by sign-up finishes only a sign-up, and one started for
reconnect only that owner's reconnect. Finishing claims it first, so two requests cannot both use it.
"""

import asyncio
import json
import os
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx
from a2a.client import A2ACardResolver, A2AClientError

from schemas.agent_urls import agent_url_error, enrolled_endpoint
from schemas.json_text import last_json_object
from schemas.proposals import domains
from schemas.reply_format import reply_format, verdicts

TIMEOUT = httpx.Timeout(10.0, connect=5.0)
PENDING_SECONDS = 30 * 60
CHECKS_PER_CONNECT = 5
TASK_NOT_FOUND = -32001
A2A_HEADERS = {"A2A-Version": "1.0"}
SAMPLE_SECONDS = 60
SAMPLE_POLL_SECONDS = 1.0
SAMPLE_WORKING = ("TASK_STATE_SUBMITTED", "TASK_STATE_WORKING")
NO_SAMPLE_ANSWER = "It didn't answer a sample plan check. Check the Groups key."
SAMPLE_TOO_SLOW = "It didn't answer a sample plan check in time."


class ConnectError(Exception):
    """One short plain reason, shown to the person as it is."""


def allow_local() -> bool:
    return os.environ.get("ALLOW_LOCAL_AGENT_URLS") == "1"


async def read_card(url: str, transport: httpx.AsyncBaseTransport | None = None) -> dict:
    """The agent's `{url, rpc_url, name, chat}` from its Agent Card; `transport` is for tests."""
    if agent_url_error(url, allow_local()):
        raise ConnectError("That address isn't allowed")
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, transport=transport) as http:
        try:
            card = await A2ACardResolver(http, url).get_agent_card()
        except (A2AClientError, httpx.HTTPError):
            raise ConnectError("No agent at that address") from None
    if any(not enrolled_endpoint(i.url, url) for i in card.supported_interfaces):
        raise ConnectError("Its card points somewhere else")
    rpc = next((i.url for i in card.supported_interfaces if i.protocol_binding == "JSONRPC"), None)
    if not rpc:
        raise ConnectError("No agent at that address")
    return {"url": url, "rpc_url": rpc, "name": card.name, "chat": "text/plain" in card.default_input_modes}


async def rpc(http: httpx.AsyncClient, rpc_url: str, key: str, method: str, params: dict) -> httpx.Response:
    return await http.post(rpc_url, headers={"Authorization": f"Bearer {key}", **A2A_HEADERS},
                           json={"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": method, "params": params})


async def get_task(http: httpx.AsyncClient, rpc_url: str, key: str, task_id: str) -> httpx.Response:
    return await rpc(http, rpc_url, key, "GetTask", {"id": task_id})


def task_not_found(response: httpx.Response) -> bool:
    try:
        body = response.json() if response.status_code == 200 else None
    except ValueError:
        return False
    error = body.get("error") if isinstance(body, dict) else None
    return isinstance(error, dict) and error.get("code") == TASK_NOT_FOUND


def sample_plan_check() -> dict:
    """A schema-valid EvaluateProposal for a made-up group, with terms built from the plan domain's own fields
    and set a week ahead."""
    fields = domains()["plan"]["proposal_fields"]
    start = (datetime.now(timezone.utc) + timedelta(days=7)).replace(minute=0, second=0, microsecond=0)
    roles = {"window_start": start, "window_end": start + timedelta(hours=1)}
    terms = {}
    for field in fields:
        if field.get("role") in roles:
            terms[field["name"]] = roles[field["role"]].isoformat()
        elif field["type"] == "enum":
            terms[field["name"]] = field["values"][0]
        elif field["type"] == "string" and field.get("required") is not False:
            terms[field["name"]] = "Sample plan"
    message_id = str(uuid.uuid4())
    return {"schema_version": "1", "message_id": message_id, "group_id": "connect-check", "type": "EvaluateProposal",
            "correlation_id": message_id, "proposal_id": "connect-check-proposal", "proposal_version": 1,
            "purpose": "evaluate", "domain": "plan", "fields": fields, "terms": terms,
            "group_purpose": json.dumps({"title": "Sample plan check",
                                         "details": "A sample plan sent while connecting. No group exists."})}


def has_verdict(task: dict) -> bool:
    """Whether the finished task holds an Evaluation data part with a valid verdict, or a text reply whose last
    JSON object has one."""
    artifacts = task.get("artifacts", [])
    if not isinstance(artifacts, list):
        return False
    for artifact in artifacts:
        if not isinstance(artifact, dict) or not isinstance(artifact.get("parts"), list):
            return False
        if any(not isinstance(part, dict) for part in artifact["parts"]):
            return False
    data = [p["data"] for a in artifacts for p in a.get("parts", []) if isinstance(p.get("data"), dict)]
    if data:
        return data[0].get("verdict") in verdicts()
    texts = ["\n".join(p["text"] for p in a.get("parts", []) if isinstance(p.get("text"), str)) for a in artifacts]
    answer = last_json_object(next((t for t in reversed(texts) if t.strip()), ""))
    return answer is not None and answer.get("verdict") in verdicts()


async def sample_check(http: httpx.AsyncClient, agent: dict):
    """Sends one sample plan check on the groups key, returning immediately, and polls its task. Raises
    ConnectError unless the task finishes within SAMPLE_SECONDS with a verdict. The reply is not kept."""
    payload = sample_plan_check()
    message = {"messageId": payload["message_id"], "role": "ROLE_USER",
               "parts": [{"data": payload}, {"text": reply_format()}]}
    try:
        async with asyncio.timeout(SAMPLE_SECONDS):
            response = await rpc(http, agent["rpc_url"], agent["coordinator_token"], "SendMessage",
                                 {"message": message, "configuration": {"returnImmediately": True}})
            task = result_task(response)
            while task and task.get("status", {}).get("state") in SAMPLE_WORKING:
                await asyncio.sleep(SAMPLE_POLL_SECONDS)
                response = await get_task(http, agent["rpc_url"], agent["coordinator_token"], task["id"])
                task = result_task(response)
    except (TimeoutError, httpx.TimeoutException):
        raise ConnectError(SAMPLE_TOO_SLOW) from None
    if not task or task["status"]["state"] != "TASK_STATE_COMPLETED" or not has_verdict(task):
        raise ConnectError(NO_SAMPLE_ANSWER)


def result_task(response: httpx.Response) -> dict | None:
    """The task in a SendMessage or GetTask answer; None when the agent did not return one."""
    try:
        body = response.json() if response.status_code == 200 else None
    except ValueError:
        return None
    result = body.get("result") if isinstance(body, dict) and "error" not in body else None
    task = result.get("task", result) if isinstance(result, dict) else None
    if not isinstance(task, dict) or not isinstance(task.get("id"), str) or not task["id"]:
        return None
    status = task.get("status")
    return task if isinstance(status, dict) and isinstance(status.get("state"), str) else None


async def check(agent: dict, transport: httpx.AsyncBaseTransport | None = None):
    """Requires the agent to refuse a wrong key, accept its keys and answer a sample plan check on the groups key."""
    task_id = str(uuid.uuid4())
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, transport=transport) as http:
        try:
            wrong = await get_task(http, agent["rpc_url"], secrets.token_urlsafe(32), task_id)
            if wrong.status_code not in (401, 403):
                raise ConnectError("It accepted a wrong key")
            keys = [("coordinator_token", "It refused the Groups key"), ("chat_token", "It refused the Chat key")]
            for key, refused in keys:
                if agent.get(key) and not task_not_found(await get_task(http, agent["rpc_url"], agent[key], task_id)):
                    raise ConnectError(refused)
            await sample_check(http, agent)
        except httpx.HTTPError:
            raise ConnectError("No answer at that address") from None


class Connects:
    """Pending connects by id, in memory, each until it is used or 30 minutes pass. `owner_id` is the owner a
    reconnect was started for, None for a sign-up."""

    def __init__(self):
        self._pending: dict[str, dict] = {}

    def _forget_expired(self):
        now = time.monotonic()
        for connect_id in [k for k, v in self._pending.items() if v["expires"] <= now]:
            del self._pending[connect_id]

    def start(self, agent: dict, owner_id: str | None) -> tuple[str, dict]:
        self._forget_expired()
        connect = {**agent, "owner_token": secrets.token_urlsafe(32), "coordinator_token": secrets.token_urlsafe(32),
                   "chat_token": secrets.token_urlsafe(32) if agent["chat"] else None, "owner_id": owner_id,
                   "checks": 0, "checked": False, "claimed": False, "expires": time.monotonic() + PENDING_SECONDS}
        connect_id = secrets.token_urlsafe(16)
        self._pending[connect_id] = connect
        return connect_id, connect

    def get(self, connect_id: str) -> dict | None:
        self._forget_expired()
        return self._pending.get(connect_id)

    def claim(self, connect_id: str, owner_id: str | None) -> dict | None:
        """The connect, now held by the caller, when it passed Check, belongs to this flow and no one holds it."""
        connect = self.get(connect_id)
        if not connect or not connect["checked"] or connect["claimed"] or connect["owner_id"] != owner_id:
            return None
        connect["claimed"] = True
        return connect

    def release(self, connect_id: str):
        """Lets the person try again with a connect whose sign-up or reconnect failed."""
        if connect_id in self._pending:
            self._pending[connect_id]["claimed"] = False

    def used(self, connect_id: str):
        self._pending.pop(connect_id, None)
