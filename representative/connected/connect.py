"""Connecting a person's own A2A agent (spec section 5): reading its Agent Card, issuing its keys, and Check.

The address must pass the enrollment URL rules and the card's interfaces must sit under it. The keys are the
owner token (never shown), the groups key (the coordinator token) and, when the card lists text input, the chat
key. Check sends three GetTask calls for a task id that does not exist, so none reaches the agent's model: a
random wrong key must be refused with 401, and the groups key and chat key must each be accepted, which shows as
"task not found". A pending connect lives in memory for 30 minutes; nothing is written until sign-up or reconnect.
A connect belongs to the flow that started it: one started by sign-up finishes only a sign-up, and one started for
reconnect only that owner's reconnect. Finishing claims it first, so two requests cannot both use it.
"""

import os
import secrets
import time
import uuid

import httpx
from a2a.client import A2ACardResolver, A2AClientError

from schemas.agent_urls import agent_url_error, enrolled_endpoint

TIMEOUT = httpx.Timeout(10.0, connect=5.0)
PENDING_SECONDS = 30 * 60
CHECKS_PER_CONNECT = 5
TASK_NOT_FOUND = -32001
A2A_HEADERS = {"A2A-Version": "1.0"}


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


async def get_task(http: httpx.AsyncClient, rpc_url: str, key: str, task_id: str) -> httpx.Response:
    return await http.post(rpc_url, headers={"Authorization": f"Bearer {key}", **A2A_HEADERS},
                           json={"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "GetTask", "params": {"id": task_id}})


def task_not_found(response: httpx.Response) -> bool:
    try:
        return response.status_code == 200 and response.json().get("error", {}).get("code") == TASK_NOT_FOUND
    except ValueError:
        return False


async def check(agent: dict, transport: httpx.AsyncBaseTransport | None = None):
    """Raises ConnectError with the reason unless the agent refuses a wrong key and accepts the keys issued."""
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
