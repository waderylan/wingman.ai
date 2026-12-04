"""The connected part of an account's runtime: the person's own A2A agent is their representative.

It has no personal records, no coordination worker and no A2A app. It joins the owner's invitations with the
owner token, which never leaves this service, reporting only `verdict` and `reason_categories` (spec section 8);
`memberships.json` records each group joined or left so a join is idempotent and survives a restart. It relays
Chat to the agent when the agent chats, and its Check again asks the coordinator to check a group's plan again.
When it starts it reads the agent's card again and keeps the card's current name and JSON-RPC address.
"""

import json
from contextlib import AsyncExitStack
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from representative.agent.context_changes import check_again
from representative.agent.intake import Intake
from representative.agent.membership import Membership
from representative.coordinator_client import CoordinatorOwnerAPI
from representative.chat.api import Message, build_owner_app
from representative.chat.inspector import RelayInspector
from representative.chat.sessions import Sessions
from representative.connected.connect import ConnectError, read_card
from representative.connected.relay import ChatRelay, NoReply, Unreachable
from representative.disclosure.gate import load_grants
from representative.json_files import write_json
from representative.models.client import ModelClient
from representative.runtime import OwnerRuntime, nothing
from schemas.proposals import domains as load_domains

CONNECTED_OPERATIONS = ["verdict", "reason_categories"]


class ConnectedMembership(Membership):
    """Joins and leaves exactly as a hosted account does, always reporting the connected operations."""

    def operations(self, sharing: dict, fields: list[str]) -> list[str]:
        return list(CONNECTED_OPERATIONS)


class Connected:
    def __init__(self, agent: dict, relay: ChatRelay | None, coordinator: CoordinatorOwnerAPI,
                 membership: ConnectedMembership):
        self.representative = {"kind": "connected", "name": agent["name"], "chat": relay is not None}
        self.relay = relay
        self.coordinator = coordinator
        self.membership = membership

    def questions(self, group_id=None) -> list[dict]:
        return []

    async def home_extras(self, groups: list[dict]) -> dict:
        return {"questions": [], "calendar_sync": {}, "confirmations": [], "lockouts": []}

    async def group_extras(self, group_id: str, proposal_id: str | None) -> dict:
        return {"owner_questions": []}

    def add_routes(self, app: FastAPI, owner, progress):
        @app.post("/api/groups/{group_id}/check-again")
        async def group_check_again(group_id: str, request: Request):
            owner(request)
            if load_grants(self.membership.grants_path).get(group_id, {}).get("withdrawn"):
                raise HTTPException(409, "You left this group")
            group = (await self.coordinator.group(group_id))["group"]
            if not group.get("current_proposal_id"):
                raise HTTPException(409, "There's no plan to check yet")
            result = await check_again(self.coordinator, group_id, group["current_proposal_id"])
            if "reevaluating" not in result:
                raise HTTPException(409, result["detail"])
            return result

        if not self.relay:
            return
        relay = self.relay
        relay.progress = progress

        @app.get("/api/chat")
        async def transcript(request: Request):
            owner(request)
            return {"entries": relay.transcript()}

        @app.post("/api/chat")
        async def send(body: Message, request: Request):
            owner(request)
            if not body.operation_id:
                raise HTTPException(422, "a message identifier is required")
            try:
                return await relay.reply(body.message, body.operation_id)
            except NoReply:
                raise HTTPException(504, "No reply yet") from None
            except Unreachable:
                raise HTTPException(502, f"{relay.agent['name']} didn't answer. Try again.") from None


async def current_agent(data_dir: Path, credentials: dict) -> dict:
    """The agent with the name and JSON-RPC address its card gives now, saved when they changed. A card that cannot be
    read, or is refused by the connect rules, leaves the stored values."""
    agent = credentials["agent"]
    try:
        card = await read_card(agent["url"])
    except ConnectError:
        return agent
    current = {**agent, "name": card["name"], "rpc_url": card["rpc_url"]}
    if current != agent:
        write_json(data_dir / "credentials.json", {**credentials, "agent": current})
    return current


async def open_connected_runtime(data_dir: Path, coordinator_url: str, sessions: Sessions, intake_model: ModelClient,
                                 inspect: bool = False) -> OwnerRuntime:
    """Builds a connected account's runtime from its state directory; New group runs on this app's intake model."""
    credentials = json.loads((data_dir / "credentials.json").read_text(encoding="utf-8"))
    profile = json.loads((data_dir / "profile.json").read_text(encoding="utf-8"))
    owner_id = profile["id"]
    intake_model = intake_model.for_owner(owner_id, data_dir / "model_calls.jsonl")
    domains = load_domains()
    coordinator = CoordinatorOwnerAPI(coordinator_url, credentials["owner_token"])
    membership = ConnectedMembership(coordinator, data_dir / "memberships.json", data_dir / "sharing.json")
    agent = await current_agent(data_dir, credentials)
    relay = ChatRelay(data_dir, agent, credentials["chat_token"]) if credentials.get("chat_token") else None
    sync_cursor = None

    async def join_invitations():
        nonlocal sync_cursor
        changes = await coordinator.sync(sync_cursor)
        await membership.sync(changes)
        sync_cursor = changes["cursor"]

    async with AsyncExitStack() as stack:
        stack.push_async_callback(coordinator.close)
        if relay:
            stack.push_async_callback(relay.close)
        checkpointer = await stack.enter_async_context(AsyncSqliteSaver.from_conn_string(str(data_dir / "approvals.sqlite")))
        intake = Intake(profile, domains, intake_model, data_dir / "intake")
        owner_app = build_owner_app(profile, sessions, coordinator, checkpointer, intake, membership, domains,
                                    Connected(agent, relay, coordinator, membership),
                                    inspector=RelayInspector(data_dir) if inspect else None)
        return OwnerRuntime(owner_id, owner_app, None, coordinator, membership, join_invitations, nothing,
                            stack.pop_all().aclose)
