"""Runs one representative copy: `python -m representative --config representative/config/<persona>.json`.

Starts two servers: the A2A adapter (reachable by the coordinator) and the owner page with
chat and approvals (bound to localhost, opened under its own hostname). The coordination worker
gets a read-only view of the owner's Nextcloud calendar and preferences; only the owner chat gets
the write tools. Context-change notices that could not be delivered are sent again every
RETRY_SECONDS.
"""

import argparse
import asyncio
import json
import logging
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from dotenv import load_dotenv
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from representative.a2a_adapter.server import build_a2a_app
from representative.a2a_adapter.worker import CoordinationWorker
from representative.agent.context_changes import ContextChanges
from representative.chat.approvals import CoordinatorOwnerAPI, build_owner_app
from representative.models.client import ModelClient
from representative.agent.owner_chat import OwnerChat
from representative.disclosure.probing import RequestLedger
from representative.tools.nextcloud import CalendarReader, CalendarWriter, NextcloudAccount, Notes
from representative.tools.personal_context import NextcloudContext

ROOT = Path(__file__).resolve().parents[1]
RETRY_SECONDS = 30


def load_config(path: Path) -> dict:
    config = json.loads(path.read_text(encoding="utf-8"))
    config["data_dir"] = ROOT / config["data_dir"]
    return config


async def run(config: dict):
    data_dir = config["data_dir"]
    credentials_path = data_dir / "credentials.json"
    if not credentials_path.exists():
        raise SystemExit(f"{credentials_path} is missing; run infra/local/seed.py first")
    credentials = json.loads(credentials_path.read_text(encoding="utf-8"))
    profile = json.loads((data_dir / "profile.json").read_text(encoding="utf-8"))
    fields = [f for domain in profile["domains"]
              for f in json.loads((ROOT / "domains" / f"{domain}.json").read_text(encoding="utf-8"))["proposal_fields"]]
    account = NextcloudAccount(**credentials["nextcloud"])
    preferences_path = data_dir / "preferences.json"

    name = profile["name"]
    model = ModelClient(config["models"], ledger=data_dir / "model_calls.jsonl")
    worker = CoordinationWorker(NextcloudContext(profile, CalendarReader(account), preferences_path), model)
    ledger = RequestLedger(data_dir / "requests.sqlite")
    a2a_app = build_a2a_app(name, config["a2a"]["public_url"], worker, data_dir / "grants.json", ledger,
                            credentials["coordinator_token"])
    coordinator = CoordinatorOwnerAPI(config["coordinator_url"], credentials["owner_token"])
    notifier = ContextChanges(worker, ledger, data_dir / "grants.json", coordinator,
                              data_dir / "pending_notices.json")

    async def resend_notices():
        while True:
            await asyncio.sleep(RETRY_SECONDS)
            await notifier.send_pending()

    async with (AsyncSqliteSaver.from_conn_string(str(data_dir / "approvals.sqlite")) as checkpointer,
                AsyncSqliteSaver.from_conn_string(str(data_dir / "confirmations.sqlite")) as confirmations):
        chat = OwnerChat(NextcloudContext(profile, CalendarReader(account), preferences_path), CalendarWriter(account),
                         Notes(account), preferences_path, fields, model, data_dir / "chat_transcript.jsonl",
                         confirmations, notifier)
        owner_app = build_owner_app(name, config["persona"], config["owner_page_url"], credentials, coordinator,
                                    checkpointer, chat, ledger)
        servers = [
            uvicorn.Server(uvicorn.Config(a2a_app, host=config["a2a"]["host"], port=config["a2a"]["port"],
                                          log_level="info")),
            uvicorn.Server(uvicorn.Config(owner_app, host="127.0.0.1", port=urlsplit(config["owner_page_url"]).port,
                                          log_level="warning")),
        ]
        logging.getLogger(__name__).info("%s: A2A on %s, owner page on %s", name, config["a2a"]["public_url"],
                                         config["owner_page_url"])
        try:
            await asyncio.gather(resend_notices(), *(server.serve() for server in servers))
        finally:
            await model.close()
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
