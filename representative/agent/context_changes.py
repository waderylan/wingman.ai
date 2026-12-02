"""Owner path: tells the coordinator which groups' evaluation inputs changed, without saying what changed.

After the owner saves a change, the deterministic inputs of the last proposal this copy evaluated
for each group with an active grant are computed again. A group is notified with a ContextChanged
message only when they differ from what that evaluation used, or cannot be computed. Notices that
cannot be delivered stay in a file and are sent again.
"""

import json
import asyncio
import os
import logging
import secrets
import time
import uuid
from pathlib import Path

import httpx

from representative.a2a_adapter.worker import CoordinationWorker
from representative.disclosure.gate import load_grants
from representative.disclosure.probing import RequestLedger
from representative.json_files import write_json
from representative.tools.personal_context import read_snapshot

log = logging.getLogger(__name__)
FINISHED = ("Agreed", "Closed")
NOTICES_AT_ONCE = 5


def context_changed(group_id: str, proposal_id: str, context_revision: str) -> dict:
    message_id = str(uuid.uuid4())
    return {"schema_version": "1", "message_id": message_id, "group_id": group_id, "type": "ContextChanged",
            "correlation_id": message_id, "proposal_id": proposal_id, "context_revision": context_revision}


async def check_again(coordinator, group_id: str, proposal_id: str) -> dict:
    """Asks the coordinator to check the group's current plan again with this owner's representative, saying
    nothing about why; used by Check again, reconnect and the switch to hosted."""
    return await coordinator.context_changed(context_changed(group_id, proposal_id, secrets.token_hex(8)))


class PendingNotices:
    def __init__(self, coordinator, pending_path: Path):
        self.coordinator = coordinator
        self.pending_path = pending_path
        self._lock = asyncio.Lock()

    def _pending(self) -> dict:
        return json.loads(self.pending_path.read_text(encoding="utf-8")) if self.pending_path.exists() else {}

    def _save_pending(self, pending: dict):
        temporary = self.pending_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(pending, indent=2), encoding="utf-8")
        os.replace(temporary, self.pending_path)

    async def send_pending(self) -> list[str]:
        async with self._lock:
            return await self._send_pending()

    async def _send_pending(self) -> list[str]:
        """Sends every queued notice, a few at a time; returns one line per notice that has something to say,
        in queue order. A delivered notice leaves the queue at once, so a stop part-way resends only the rest."""
        slots = asyncio.Semaphore(NOTICES_AT_ONCE)

        async def send(group_id: str, message: dict) -> str | None:
            async with slots:
                try:
                    result = await self.coordinator.context_changed(message)
                except httpx.HTTPError:
                    return "Not sent yet"
            # No await below: the queue file is read and rewritten without another notice interleaving.
            self._delivered(group_id, message)
            pending = self._pending()
            pending.pop(group_id, None)
            self._save_pending(pending)
            if result.get("reevaluating"):
                return f"{result['group_title']} · re-checking"
            if result.get("asked_to_reopen"):
                return f"{result['group_title']} · conflicts with the agreed plan"
            if "reevaluating" not in result:
                return f"The coordinator refused the notice: {result['detail']}"
            return None

        lines = await asyncio.gather(*(send(group_id, message) for group_id, message in self._pending().items()))
        return [line for line in lines if line]

    def _delivered(self, group_id, message):
        pass


class PlanningRefresh(PendingNotices):
    """Owner-local replacement intent and the same durable ContextChanged delivery queue."""
    def __init__(self, data_dir: Path, coordinator):
        super().__init__(coordinator, data_dir / "planning_refresh.json")
        self.intent_path = data_dir / "planning_refresh.json"

    def intent(self):
        return json.loads(self.intent_path.read_text(encoding="utf-8")) if self.intent_path.exists() else {}

    def begin(self):
        previous = self.intent()
        intent = {"generation": str(uuid.uuid4()), "delivered": {}, "pending": {}}
        write_json(self.intent_path, intent)
        return intent["generation"], previous

    def restore(self, generation, previous):
        if self.intent().get("generation") == generation:
            write_json(self.intent_path, previous)

    def _pending(self):
        return self.intent().get("pending", {})

    def _save_pending(self, pending):
        intent = self.intent()
        intent["pending"] = pending
        write_json(self.intent_path, intent)

    def _delivered(self, group_id, message):
        intent = self.intent()
        intent["delivered"][group_id] = message["proposal_id"]
        write_json(self.intent_path, intent)

    async def resume(self):
        async with self._lock:
            intent = self.intent()
            if not intent:
                return
            home = await self.coordinator.home()
            groups = {g["id"]: g for g in home["groups"] if g["state"] not in FINISHED
                      and not g.get("left") and g.get("current_proposal_id")}
            pending = {group_id: message for group_id, message in self._pending().items()
                       if group_id in groups and group_id not in intent["delivered"]}
            for group_id, group in groups.items():
                proposal_id = group["current_proposal_id"]
                if group_id in intent["delivered"] or group_id in pending:
                    continue
                identity = str(uuid.uuid5(uuid.UUID(intent["generation"]), f"{group_id}:{proposal_id}"))
                message = context_changed(group_id, proposal_id, uuid.UUID(identity).hex[:16])
                message.update(message_id=identity, correlation_id=identity)
                pending[group_id] = message
            self._save_pending(pending)
            await self._send_pending()
            remaining = self._pending()
            if not remaining:
                write_json(self.intent_path, {})


class ContextChanges(PendingNotices):
    def __init__(self, worker: CoordinationWorker, ledger: RequestLedger, grants_path: Path, coordinator,
                 pending_path: Path):
        super().__init__(coordinator, pending_path)
        self.worker = worker
        self.ledger = ledger
        self.grants_path = grants_path
        self._wanted = False
        self._runner: asyncio.Task | None = None

    async def context_changed(self) -> list[str]:
        """Queues a notice for every affected group, sends the queue, and returns one line per group."""
        async with self._lock:
            return await self._context_changed()

    def request_check(self):
        """Checks every group without making the caller wait, for changes whose screen shows no notices.

        Requests made while a check runs are covered by one more check after it. A check that fails is logged
        and tried again by the periodic poll, which notices the changed revision.
        """
        self._wanted = True
        if self._runner is None or self._runner.done():
            self._runner = asyncio.create_task(self._run_checks())

    async def _run_checks(self):
        while self._wanted:
            self._wanted = False
            started = time.monotonic()
            try:
                await self.context_changed()
            except Exception:
                log.exception("could not check the groups after a change; the next poll tries again")
                return
            log.info("checked the groups after a change in %.1f s", time.monotonic() - started)

    async def stop(self):
        """Cancels a check in progress. Notices already queued stay on disk, and the first poll after a restart
        checks again."""
        if self._runner is not None:
            self._runner.cancel()
            await asyncio.gather(self._runner, return_exceptions=True)

    async def _context_changed(self) -> list[str]:
        pending = self._pending()
        with read_snapshot():  # every group asks about the same notes and calendar
            for group_id, grant in load_grants(self.grants_path).items():
                last = self.ledger.last_evaluation(group_id)
                if grant.get("revoked") or last is None:
                    continue
                try:
                    changed = await asyncio.to_thread(self.worker.inputs_fingerprint, last) != last["fingerprint"]
                except Exception:
                    log.exception("could not recompute the inputs of %s; notifying", last["proposal_id"])
                    changed = True
                if changed:
                    pending[group_id] = context_changed(group_id, last["proposal_id"],
                                                        await asyncio.to_thread(self.worker.source.context_revision))
        self._save_pending(pending)
        return await self._send_pending()
