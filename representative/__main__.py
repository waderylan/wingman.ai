"""Runs one representative copy: `python -m representative --config representative/config/<persona>.json`.

Starts two servers: the A2A adapter (reachable by the coordinator) and the owner's app (bound to
localhost, opened under its own hostname). The coordination worker gets a read-only view of the owner's
Nextcloud calendar and preferences; only the owner write path gets write access. Background loops:
every SYNC_SECONDS the copy joins groups the owner was invited to; every RETRY_SECONDS it resends
undelivered context-change notices and reads the calendar's ctag, so an edit made directly in Nextcloud
is checked against the groups within that interval.
"""

import argparse
import asyncio
import json
import logging
from contextlib import AsyncExitStack
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from dotenv import load_dotenv
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from representative.a2a_adapter.server import build_a2a_app
from representative.a2a_adapter.worker import CoordinationWorker
from representative.agent.context_changes import ContextChanges
from representative.agent.commitments import AgreedCommitments
from representative.agent.intake import Intake
from representative.agent.membership import Membership
from representative.agent.owner_chat import OwnerChat
from representative.agent.owner_writes import OwnerWrites
from representative.chat.api import CoordinatorOwnerAPI, build_owner_app
from representative.disclosure.probing import RequestLedger
from representative.models.client import ModelClient
from representative.tools.nextcloud import CalendarReader, CalendarWriter, NextcloudAccount, Notes, NotesReader
from representative.tools.personal_context import NextcloudContext
from schemas.proposals import domains as load_domains

ROOT = Path(__file__).resolve().parents[1]
RETRY_SECONDS = 30
SYNC_SECONDS = 5
log = logging.getLogger(__name__)


def load_config(path: Path) -> dict:
    config = json.loads(path.read_text(encoding="utf-8"))
    config["data_dir"] = ROOT / config["data_dir"]
    return config


async def every(seconds: float, step):
    while True:
        await asyncio.sleep(seconds)
        try:
            await step()
        except Exception:
            log.exception("background step failed; trying again in %s s", seconds)


async def run(config: dict):
    ledger_path = config["data_dir"] / "model_calls.jsonl"
    async with AsyncExitStack() as resources:
        model = ModelClient(config["models"], ledger=ledger_path)
        resources.push_async_callback(model.close)
        intake_model = ModelClient(config.get("intake_models", config["models"]), ledger=ledger_path,
                                   purpose="intake", timeout_seconds=15.0)
        resources.push_async_callback(intake_model.close)
        await run_owner(config, model, intake_model)


async def run_owner(config: dict, model: ModelClient, intake_model: ModelClient):
    data_dir = config["data_dir"]
    credentials_path = data_dir / "credentials.json"
    if not credentials_path.exists():
        raise SystemExit(f"{credentials_path} is missing; run infra/local/seed.py first")
    credentials = json.loads(credentials_path.read_text(encoding="utf-8"))
    profile = json.loads((data_dir / "profile.json").read_text(encoding="utf-8"))
    domains = load_domains()
    account = NextcloudAccount(**credentials["nextcloud"])
    preferences_path = data_dir / "preferences.json"
    grants_path = data_dir / "grants.json"

    name = profile["name"]
    reader = CalendarReader(account)
    calendar_writer = CalendarWriter(account)
    commitments = AgreedCommitments(data_dir / "commitments.sqlite", calendar_writer, owner_id=profile["id"])
    source = NextcloudContext(profile, reader, preferences_path, NotesReader(account), commitments.readonly())
    worker = CoordinationWorker(source, model, evidence_path=data_dir / "private_evidence.sqlite")
    source.judgment_revision = worker.evidence.answers_revision
    ledger = RequestLedger(data_dir / "requests.sqlite")
    a2a_app = build_a2a_app(name, config["a2a"]["public_url"], worker, grants_path, ledger,
                            credentials["coordinator_token"])
    coordinator = CoordinatorOwnerAPI(config["coordinator_url"], credentials["owner_token"])
    notifier = ContextChanges(worker, ledger, grants_path, coordinator, data_dir / "pending_notices.json")
    commitments.after = notifier.context_changed
    membership = Membership(coordinator, grants_path, data_dir / "sharing.json")
    seen = {"revision": None}

    async def sources_changed_elsewhere():
        revision = await asyncio.to_thread(source.context_revision)
        if seen["revision"] != revision:
            await notifier.context_changed()
        seen["revision"] = revision

    async def resend_and_poll():
        await notifier.send_pending()
        await sources_changed_elsewhere()

    async def join_invitations():
        await chat.recover_pending()
        home = await coordinator.home()
        await membership.sync(home)
        views = []
        for group in home["groups"]:
            if group["state"] != "Agreed" or group.get("left"):
                continue
            saved = commitments.status(group["id"])
            if (saved and saved["event"]["proposal_id"] == group["current_proposal_id"]
                    and saved["event"]["summary"] == commitments.title_for(group)):
                continue
            try:
                views.append(await coordinator.group(group["id"]))
            except Exception:
                log.warning("could not read an agreed group; calendar sync retries")
        await commitments.reconcile(views)

    async with (AsyncSqliteSaver.from_conn_string(str(data_dir / "approvals.sqlite")) as checkpointer,
                AsyncSqliteSaver.from_conn_string(str(data_dir / "confirmations.sqlite")) as confirmations,
                AsyncSqliteSaver.from_conn_string(str(data_dir / "chat_work.sqlite")) as chat_checkpointer):
        writes = OwnerWrites(calendar_writer, Notes(account), preferences_path, domains, notifier,
                             confirmations)
        chat = OwnerChat(NextcloudContext(profile, CalendarReader(account), preferences_path,
                                         NotesReader(account), commitments.readonly()), writes, model,
                         data_dir / "chat_transcript.jsonl", checkpointer=chat_checkpointer)
        intake = Intake(profile, domains, intake_model, data_dir / "intake")
        owner_app = build_owner_app(profile, config["owner_page_url"], credentials, coordinator, checkpointer,
                                    writes, chat, intake, membership, ledger, commitments=commitments,
                                    private_evaluation=worker.private_evaluation, worker=worker)
        servers = [
            uvicorn.Server(uvicorn.Config(a2a_app, host=config["a2a"]["host"], port=config["a2a"]["port"],
                                          log_level="info")),
            uvicorn.Server(uvicorn.Config(owner_app, host="127.0.0.1", port=urlsplit(config["owner_page_url"]).port,
                                          log_level="warning")),
        ]
        log.info("%s: A2A on %s, app on %s", name, config["a2a"]["public_url"], config["owner_page_url"])
        try:
            await asyncio.gather(every(RETRY_SECONDS, resend_and_poll), every(SYNC_SECONDS, join_invitations),
                                 *(server.serve() for server in servers))
        finally:
            await coordinator.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(run(load_config(args.config)))


if __name__ == "__main__":
    main()
