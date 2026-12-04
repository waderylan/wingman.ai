"""The representative service: every account's runtime in one process.

All runtimes start with the service and a sign-up starts one more. A hosted account's runtime has its A2A app
mounted under /a2a/<owner id>; a connected account's runtime has none, since its agent runs elsewhere. One
scheduler runs every runtime's invitation sync and resend-and-poll steps, each runtime's step as its own task: a
failure in one runtime is logged and does not stop the others, a slow runtime does not delay them, and a step that
is still running for a runtime is not started again for it. Reconnect and the switch to hosted replace a
connected account's runtime and then ask every group still planning to check its plan again.
"""

import asyncio
import logging
import secrets
from pathlib import Path

from starlette.applications import Starlette

from representative.accounts import Accounts
from representative.agent.context_changes import PlanningRefresh
from representative.chat.sessions import Sessions
from representative.connected.runtime import open_connected_runtime
from representative.models.client import ModelClient
from representative.provisioning import Provisioner
from representative.runtime import OwnerRuntime, open_runtime

RETRY_SECONDS = 30
SYNC_SECONDS = 5
log = logging.getLogger(__name__)


def session_secret(state_dir: Path) -> bytes:
    """Load the stable session signing key, creating it once in the service state directory."""
    path = state_dir / "session_secret"
    if not path.exists():
        path.write_text(secrets.token_urlsafe(32), encoding="utf-8")
    return path.read_text(encoding="utf-8").encode()


class NotConnected(Exception):
    """Reconnect and the switch to hosted are only for a connected account."""


class Service:
    """Own all hosted and connected account runtimes and their background coordination steps."""

    def __init__(self, state_dir: Path, app_url: str, coordinator_url: str, accounts: Accounts, provisioner: Provisioner,
                 model: ModelClient, intake_model: ModelClient, inspect: bool = False):
        self.state_dir = state_dir
        self.coordinator_url = coordinator_url
        self.accounts = accounts
        self.provisioner = provisioner
        self.model = model
        self.intake_model = intake_model
        self.inspect = inspect
        self.sessions = Sessions(session_secret(state_dir), accounts.session_generation, secure=app_url.startswith("https://"))
        self.runtimes: dict[str, OwnerRuntime] = {}
        self.a2a_host = Starlette()
        self._sign_up_lock = asyncio.Lock()
        self._refresh_locks: dict[str, asyncio.Lock] = {}

    def _refresh_lock(self, owner_id):
        return self._refresh_locks.setdefault(owner_id, asyncio.Lock())

    async def _open_hosted(self, owner_id: str) -> OwnerRuntime:
        return await open_runtime(self.state_dir / owner_id, self.provisioner.agent_url(owner_id), self.coordinator_url,
                                  self.sessions, self.model, self.intake_model, self.inspect)

    async def _open(self, owner_id: str) -> OwnerRuntime:
        """The account's runtime for its representative kind, not yet serving."""
        if self.accounts.representative(owner_id) == "connected":
            return await open_connected_runtime(self.state_dir / owner_id, self.coordinator_url, self.sessions,
                                                self.intake_model, self.inspect)
        return await self._open_hosted(owner_id)

    def _serve(self, runtime: OwnerRuntime):
        refresh = PlanningRefresh(self.state_dir / runtime.owner_id, runtime.coordinator)
        resend = runtime.resend_and_poll
        async def resend_and_poll():
            async with self._refresh_lock(runtime.owner_id):
                if self.runtimes.get(runtime.owner_id) is not runtime:
                    return
                await refresh.resume()
                await resend()
        runtime.resend_and_poll = resend_and_poll
        if runtime.a2a_app:
            self.a2a_host.mount(f"/a2a/{runtime.owner_id}", runtime.a2a_app)
        self.runtimes[runtime.owner_id] = runtime

    async def start_runtime(self, owner_id: str):
        await asyncio.to_thread(self.provisioner.recover_replacement, owner_id)
        self._serve(await self._open(owner_id))

    async def start_all(self):
        for owner_id in self.accounts.usernames():
            try:
                await self.start_runtime(owner_id)
            except Exception:
                log.exception("%s: could not start; the account cannot sign in until the service restarts", owner_id)

    async def sign_up(self, username: str, display_name: str, password: str, timezone: str, connect: dict | None = None):
        """A hosted account, or a connected one when `connect` holds a connect that passed Check."""
        profile = {"id": username, "name": display_name, "timezone": timezone, "simulated": False}
        async with self._sign_up_lock:
            if connect:
                await asyncio.to_thread(self.provisioner.create_connected, profile, password, connect)
            else:
                await asyncio.to_thread(self.provisioner.create, profile, password)
            try:
                await self.start_runtime(username)
            except BaseException:
                await asyncio.to_thread(self.provisioner.remove, username)
                raise

    async def _replace(self, runtime: OwnerRuntime):
        """Serves `runtime` in place of the owner's current one, closes the old one, and asks every group still
        planning to check its plan again."""
        old = self.runtimes.get(runtime.owner_id)
        self._serve(runtime)
        if old:
            await old.close()
        try:
            await PlanningRefresh(self.state_dir / runtime.owner_id, runtime.coordinator).resume()
        except Exception:
            log.exception("%s: could not ask the planning groups to check again", runtime.owner_id)

    async def reconnect(self, owner_id: str, connect: dict):
        """Points the connected account at the agent `connect` checked, with its new keys. If the new runtime
        cannot open, the previous agent record and credentials come back and the old runtime keeps serving."""
        async with self._sign_up_lock, self._refresh_lock(owner_id):
            if self.accounts.representative(owner_id) != "connected":
                raise NotConnected(owner_id)
            await asyncio.to_thread(self.provisioner.begin_replacement, owner_id, "connected")
            refresh = PlanningRefresh(self.state_dir / owner_id, self.runtimes[owner_id].coordinator)
            generation, previous = refresh.begin()
            undo = None
            try:
                undo = await asyncio.to_thread(self.provisioner.reconnect, owner_id, connect)
                runtime = await self._open(owner_id)
            except BaseException:
                if undo:
                    await asyncio.to_thread(undo)
                refresh.restore(generation, previous)
                raise
            try:
                await asyncio.to_thread(self.provisioner.commit_replacement, owner_id)
            except BaseException:
                await runtime.close()
                raise
            await self._replace(runtime)

    async def switch_to_hosted(self, owner_id: str):
        """Gives the connected account a representative hosted here. A failure before the account row changes
        undoes the new parts and leaves the account connected. The connected runtime's membership lock is held
        throughout, so it joins no group between the copy of its memberships and its replacement."""
        async with self._sign_up_lock, self._refresh_lock(owner_id):
            if self.accounts.representative(owner_id) != "connected":
                raise NotConnected(owner_id)
            async with self.runtimes[owner_id].membership.lock:
                await asyncio.to_thread(self.provisioner.begin_replacement, owner_id, "hosted")
                refresh = PlanningRefresh(self.state_dir / owner_id, self.runtimes[owner_id].coordinator)
                generation, previous = refresh.begin()
                undo = None
                runtime = None
                try:
                    undo = await asyncio.to_thread(self.provisioner.add_hosted, owner_id)
                    runtime = await self._open_hosted(owner_id)
                except BaseException:
                    if runtime:
                        await runtime.close()
                    if undo:
                        await asyncio.to_thread(undo)
                    refresh.restore(generation, previous)
                    raise
                try:
                    await asyncio.to_thread(self.provisioner.commit_replacement, owner_id)
                except BaseException:
                    await runtime.close()
                    raise
                await self._replace(runtime)

    async def _every(self, seconds: float, step: str):
        running: dict[str, asyncio.Task] = {}
        try:
            while True:
                await asyncio.sleep(seconds)
                for owner_id, runtime in list(self.runtimes.items()):
                    if owner_id not in running:
                        running[owner_id] = task = asyncio.create_task(self._run(owner_id, runtime, step))
                        task.add_done_callback(lambda _, owner_id=owner_id: running.pop(owner_id, None))
        finally:
            for task in list(running.values()):
                task.cancel()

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
