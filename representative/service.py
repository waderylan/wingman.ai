"""The representative service: every account's runtime in one process.

All runtimes start with the service and a sign-up starts one more. One scheduler runs every runtime's
invitation sync and resend-and-poll steps; a failure in one runtime is logged and does not stop the others.
"""

import asyncio
import logging
import secrets
from pathlib import Path

from starlette.applications import Starlette

from representative.accounts import Accounts
from representative.chat.sessions import Sessions
from representative.models.client import ModelClient
from representative.provisioning import Provisioner
from representative.runtime import OwnerRuntime, open_runtime

RETRY_SECONDS = 30
SYNC_SECONDS = 5
log = logging.getLogger(__name__)


def session_secret(state_dir: Path) -> bytes:
    path = state_dir / "session_secret"
    if not path.exists():
        path.write_text(secrets.token_urlsafe(32), encoding="utf-8")
    return path.read_text(encoding="utf-8").encode()


class Service:
    def __init__(self, state_dir: Path, app_url: str, coordinator_url: str, accounts: Accounts, provisioner: Provisioner,
                 model: ModelClient, intake_model: ModelClient):
        self.state_dir = state_dir
        self.coordinator_url = coordinator_url
        self.accounts = accounts
        self.provisioner = provisioner
        self.model = model
        self.intake_model = intake_model
        self.sessions = Sessions(session_secret(state_dir), secure=app_url.startswith("https://"))
        self.runtimes: dict[str, OwnerRuntime] = {}
        self.a2a_host = Starlette()
        self._sign_up_lock = asyncio.Lock()

    async def start_runtime(self, owner_id: str):
        runtime = await open_runtime(self.state_dir / owner_id, self.provisioner.agent_url(owner_id),
                                     self.coordinator_url, self.sessions, self.model, self.intake_model)
        self.a2a_host.mount(f"/a2a/{owner_id}", runtime.a2a_app)
        self.runtimes[owner_id] = runtime

    async def start_all(self):
        for owner_id in self.accounts.usernames():
            try:
                await self.start_runtime(owner_id)
            except Exception:
                log.exception("%s: could not start; the account cannot sign in until the service restarts", owner_id)

    async def sign_up(self, username: str, display_name: str, password: str, timezone: str):
        profile = {"id": username, "name": display_name, "timezone": timezone, "simulated": False}
        async with self._sign_up_lock:
            await asyncio.to_thread(self.provisioner.create, profile, password)
            await self.start_runtime(username)

    async def _every(self, seconds: float, step: str):
        while True:
            await asyncio.sleep(seconds)
            await asyncio.gather(*(self._run(owner_id, runtime, step) for owner_id, runtime in list(self.runtimes.items())))

    @staticmethod
    async def _run(owner_id: str, runtime: OwnerRuntime, step: str):
        try:
            await getattr(runtime, step)()
        except Exception:
            log.exception("%s: %s failed; trying again at the next interval", owner_id, step)

    async def run_background(self):
        await asyncio.gather(self._every(SYNC_SECONDS, "join_invitations"), self._every(RETRY_SECONDS, "resend_and_poll"))

    async def close(self):
        for runtime in self.runtimes.values():
            await runtime.close()
