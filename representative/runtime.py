"""One hosted owner's representative inside the service: Nextcloud clients, coordination worker, request ledger,
LangGraph savers, owner writes, owner chat, intake, membership, commitments, and the owner app and A2A app.
A connected account's runtime is built by representative/connected/runtime.py instead.

The coordination worker gets a read-only view of the owner's Nextcloud calendar and preferences; only the
owner write path gets write access. The service calls `join_invitations` every few seconds, so the
representative joins groups its owner was invited to, and `resend_and_poll` less often, so undelivered
context-change notices are resent and an edit made directly in Nextcloud is checked against the groups.
"""

import asyncio
import json
import logging
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

from fastapi import FastAPI
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from representative.a2a_adapter.server import build_a2a_app
from representative.a2a_adapter.worker import CoordinationWorker
from representative.agent.commitments import AgreedCommitments
from representative.agent.context_changes import ContextChanges
from representative.agent.intake import Intake
from representative.agent.membership import Membership
from representative.agent.owner_chat import OwnerChat
from representative.agent.owner_writes import OwnerWrites
from representative.agent.setup import Setup
from representative.coordinator_client import CoordinatorOwnerAPI
from representative.chat.api import build_owner_app
from representative.chat.hosted_routes import Hosted
from representative.chat.inspector import Inspector
from representative.chat.sessions import Sessions
from representative.disclosure.probing import RequestLedger
from representative.models.client import ModelClient
from representative.tools.nextcloud import CalendarReader, CalendarWriter, NextcloudAccount, Notes, NotesReader
from representative.tools.personal_context import NextcloudContext
from schemas.proposals import domains as load_domains

log = logging.getLogger(__name__)


@dataclass
class OwnerRuntime:
    """Resources and callable lifecycle steps for one owner's representative."""
    owner_id: str
    owner_app: FastAPI
    a2a_app: FastAPI | None  # None for a connected account, whose agent runs elsewhere
    coordinator: CoordinatorOwnerAPI
    membership: Membership
    join_invitations: Callable[[], Awaitable[None]]
    resend_and_poll: Callable[[], Awaitable[None]]
    close: Callable[[], Awaitable[None]]


async def nothing():
    """The step of a runtime that has nothing to do at that interval."""


async def sync_groups(coordinator, membership, commitments, since: str | None) -> str | None:
    """Advance the background cursor only after joins and changed agreements are handled."""
    changes = await coordinator.sync(since)
    await membership.sync(changes)
    views = []
    complete = True
    for group in changes["groups"]:
        if group.get("left") or group["state"] != "Agreed":
            continue
        saved = commitments.status(group["id"])
        if (saved and saved["event"]["proposal_id"] == group["current_proposal_id"]
                and saved["event"]["summary"] == commitments.title_for(group)):
            continue
        try:
            views.append(await coordinator.group(group["id"]))
        except Exception:
            complete = False
            log.warning("could not read an agreed group; calendar sync retries")
    await commitments.reconcile(views)
    return changes["cursor"] if complete else since


async def open_runtime(data_dir: Path, a2a_url: str, coordinator_url: str, sessions: Sessions, model: ModelClient,
                       intake_model: ModelClient, inspect: bool = False) -> OwnerRuntime:
    """Builds the runtime from the owner's state directory; `a2a_url` is where the coordinator reaches its A2A app.
    `inspect` turns on the owner's under-the-hood inspector."""
    credentials = json.loads((data_dir / "credentials.json").read_text(encoding="utf-8"))
    profile = json.loads((data_dir / "profile.json").read_text(encoding="utf-8"))
    owner_id = profile["id"]
    ledger_path = data_dir / "model_calls.jsonl"
    model = model.for_owner(owner_id, ledger_path)
    intake_model = intake_model.for_owner(owner_id, ledger_path)
    domains = load_domains()
    account = NextcloudAccount(**credentials["nextcloud"])
    preferences_path = data_dir / "preferences.json"
    grants_path = data_dir / "grants.json"

    reader = CalendarReader(account)
    calendar_writer = CalendarWriter(account)
    commitments = AgreedCommitments(data_dir / "commitments.sqlite", calendar_writer, owner_id=owner_id)
    source = NextcloudContext(profile, reader, preferences_path, NotesReader(account), commitments.readonly())
    worker = CoordinationWorker(source, model, evidence_path=data_dir / "private_evidence.sqlite")
    source.judgment_revision = worker.evidence.answers_revision
    ledger = RequestLedger(data_dir / "requests.sqlite")
    a2a_app = build_a2a_app(profile["name"], profile["simulated"], a2a_url, worker, grants_path, ledger,
                            credentials["coordinator_token"])
    coordinator = CoordinatorOwnerAPI(coordinator_url, credentials["owner_token"])
    notifier = ContextChanges(worker, ledger, grants_path, coordinator, data_dir / "pending_notices.json")
    commitments.after = notifier.context_changed
    membership = Membership(coordinator, grants_path, data_dir / "sharing.json")
    seen = {"revision": None, "sync_cursor": None}

    async def resend_and_poll():
        await notifier.send_pending()
        revision = await asyncio.to_thread(source.context_revision)
        if seen["revision"] != revision:
            await notifier.context_changed()
        seen["revision"] = revision

    async def join_invitations():
        await chat.recover_pending()
        seen["sync_cursor"] = await sync_groups(coordinator, membership, commitments, seen["sync_cursor"])

    async with AsyncExitStack() as stack:
        stack.push_async_callback(coordinator.close)
        stack.push_async_callback(notifier.stop)
        checkpointer = await stack.enter_async_context(AsyncSqliteSaver.from_conn_string(str(data_dir / "approvals.sqlite")))
        confirmations = await stack.enter_async_context(AsyncSqliteSaver.from_conn_string(str(data_dir / "confirmations.sqlite")))
        chat_checkpointer = await stack.enter_async_context(AsyncSqliteSaver.from_conn_string(str(data_dir / "chat_work.sqlite")))
        writes = OwnerWrites(calendar_writer, Notes(account), preferences_path, domains, notifier, confirmations)
        chat = OwnerChat(NextcloudContext(profile, CalendarReader(account), preferences_path, NotesReader(account),
                                          commitments.readonly()), writes, model,
                         data_dir / "chat_transcript.jsonl", checkpointer=chat_checkpointer)
        intake = Intake(profile, domains, intake_model, data_dir / "intake")
        setup = Setup(profile, domains, intake_model, writes, data_dir / "setup.json")
        stack.push_async_callback(setup.close)
        setup.resume()
        hosted = Hosted(profile, coordinator, membership, writes, chat, ledger, commitments=commitments,
                        private_evaluation=worker.private_evaluation, worker=worker, setup=setup)
        owner_app = build_owner_app(profile, sessions, coordinator, checkpointer, intake, membership, domains, hosted,
                                    inspector=Inspector(data_dir) if inspect else None)
        return OwnerRuntime(owner_id, owner_app, a2a_app, coordinator, membership, join_invitations, resend_and_poll,
                            stack.pop_all().aclose)
