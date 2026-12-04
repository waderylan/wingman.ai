"""Runs the representative service: `python -m representative --config representative/config/service.json`.

Starts two servers. The owner-app server (bound to localhost, one origin for every account) signs people in
and passes each request to the signed-in owner's app. `app_url` is the origin people use; `listen` (optional,
default the app_url port on 127.0.0.1) is where it binds, so in cloud mode the public website's address can
differ from the loopback port behind the owner-API tunnel. The A2A server is reachable by the coordinator and
serves each hosted account's A2A app under /a2a/<owner id>; it serves nothing else. Both run in one process with
every account's runtime (representative/runtime.py).
"""

import argparse
import asyncio
import json
import logging
import os
from contextlib import AsyncExitStack
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from dotenv import load_dotenv

from representative.accounts import Accounts
from representative.chat.host import build_host
from representative.models.client import ModelClient
from representative.provisioning import Provisioner
from representative.service import Service
from shared.models.quota import RemoteQuota

ROOT = Path(__file__).resolve().parents[1]
log = logging.getLogger(__name__)


def proxy_token(config: dict) -> str:
    """Cloud mode (`require_proxy_token`) needs APP_PROXY_TOKEN, the credential the public website adds;
    local mode serves the browser directly and has none."""
    if not config.get("require_proxy_token"):
        return ""
    token = os.environ.get("APP_PROXY_TOKEN", "")
    if len(token) < 32:
        raise SystemExit("require_proxy_token is set: put a random APP_PROXY_TOKEN of at least 32 characters in the environment")
    return token


async def run(config: dict):
    state_dir = ROOT / config["state_dir"]
    accounts = Accounts(state_dir / "accounts.sqlite")
    async with AsyncExitStack() as resources:
        quota = RemoteQuota(os.environ.get("MODEL_QUOTA_COORDINATOR_URL") or config["coordinator_url"])
        model = ModelClient(config["models"], quota=quota)
        resources.push_async_callback(model.close)
        intake_model = ModelClient(config.get("intake_models", config["models"]), purpose="intake", timeout_seconds=15.0,
                                   quota=quota)
        resources.push_async_callback(intake_model.close)
        provisioner = Provisioner.from_environment(state_dir, config["a2a"]["public_url"], config["coordinator_url"], accounts)
        service = Service(state_dir, config["app_url"], config["coordinator_url"], accounts, provisioner, model, intake_model,
                          config.get("inspect", False))
        resources.push_async_callback(service.close)
        await service.start_all()
        host = build_host(accounts, service.sessions, service.runtimes, service.sign_up, service.reconnect,
                          service.switch_to_hosted, config["app_url"], proxy_token=proxy_token(config))
        listen = config.get("listen") or {"host": "127.0.0.1", "port": urlsplit(config["app_url"]).port}
        servers = [
            uvicorn.Server(uvicorn.Config(service.a2a_host, host=config["a2a"]["host"], port=config["a2a"]["port"],
                                          log_level="info")),
            uvicorn.Server(uvicorn.Config(host, host=listen["host"], port=listen["port"], log_level="warning")),
        ]
        log.info("%d accounts; A2A on %s, app on %s (listening on %s:%s)", len(service.runtimes),
                 config["a2a"]["public_url"], config["app_url"], listen["host"], listen["port"])
        await asyncio.gather(service.run_background(), *(server.serve() for server in servers))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(run(json.loads(args.config.read_text(encoding="utf-8"))))


if __name__ == "__main__":
    main()
