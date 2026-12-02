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
import uuid
from pathlib import Path

import httpx

from representative.a2a_adapter.worker import CoordinationWorker
from representative.disclosure.gate import load_grants
from representative.disclosure.probing import RequestLedger

log = logging.getLogger(__name__)
FINISHED = ("Agreed", "Closed")


def context_changed(group_id: str, proposal_id: str, context_revision: str) -> dict:
    message_id = str(uuid.uuid4())
    return {"schema_version": "1", "message_id": message_id, "group_id": group_id, "type": "ContextChanged",
            "correlation_id": message_id, "proposal_id": proposal_id, "context_revision": context_revision}


async def check_again(coordinator, group_id: str, proposal_id: str) -> dict:
    """Asks the coordinator to check the group's current plan again with this owner's representative, saying
    nothing about why; used by Check again, reconnect and the switch to hosted."""
    return await coordinator.context_changed(context_changed(group_id, proposal_id, secrets.token_hex(8)))


async def check_planning_groups(coordinator):
    """Check again for every group of this owner that is still planning; agreed plans stay agreed."""
    home = await coordinator.home()
    for group in home["groups"]:
        if group["state"] not in FINISHED and not group.get("left") and group.get("current_proposal_id"):
            await check_again(coordinator, group["id"], group["current_proposal_id"])


class ContextChanges:
    def __init__(self, worker: CoordinationWorker, ledger: RequestLedger, grants_path: Path, coordinator,
                 pending_path: Path):
        self.worker = worker
        self.ledger = ledger
        self.grants_path = grants_path
        self.coordinator = coordinator
        self.pending_path = pending_path
        self._lock = asyncio.Lock()

    def _pending(self) -> dict:
        return json.loads(self.pending_path.read_text(encoding="utf-8")) if self.pending_path.exists() else {}

    def _save_pending(self, pending: dict):
        temporary = self.pending_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(pending, indent=2), encoding="utf-8")
        os.replace(temporary, self.pending_path)

    async def context_changed(self) -> list[str]:
        """Queues a notice for every affected group, sends the queue, and returns one line per group."""
        async with self._lock:
            return await self._context_changed()

    async def _context_changed(self) -> list[str]:
        pending = self._pending()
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

    async def send_pending(self) -> list[str]:
        async with self._lock:
            return await self._send_pending()

    async def _send_pending(self) -> list[str]:
        lines = []
        for group_id, message in self._pending().items():
            try:
                result = await self.coordinator.context_changed(message)
            except httpx.HTTPError:
                lines.append("Not sent yet")
                continue
            pending = self._pending()
            pending.pop(group_id, None)
            self._save_pending(pending)
            if result.get("reevaluating"):
                lines.append(f"{result['group_title']} · re-checking")
            elif result.get("asked_to_reopen"):
                lines.append(f"{result['group_title']} · conflicts with the agreed plan")
            elif "reevaluating" not in result:
                lines.append(f"The coordinator refused the notice: {result['detail']}")
        return lines
