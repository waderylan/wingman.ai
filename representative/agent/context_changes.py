"""Owner path: tells the coordinator which groups' evaluation inputs changed, without saying what changed.

After the owner saves a change, the deterministic inputs of the last proposal this copy evaluated
for each group with an active grant are computed again. A group is notified with a ContextChanged
message only when they differ from what that evaluation used, or cannot be computed. Notices that
cannot be delivered stay in a file and are sent again.
"""

import json
import logging
import uuid
from pathlib import Path

import httpx

from representative.a2a_adapter.worker import CoordinationWorker
from representative.disclosure.gate import load_grants
from representative.disclosure.probing import RequestLedger

log = logging.getLogger(__name__)


class ContextChanges:
    def __init__(self, worker: CoordinationWorker, ledger: RequestLedger, grants_path: Path, coordinator,
                 pending_path: Path):
        self.worker = worker
        self.ledger = ledger
        self.grants_path = grants_path
        self.coordinator = coordinator
        self.pending_path = pending_path

    def _pending(self) -> dict:
        return json.loads(self.pending_path.read_text(encoding="utf-8")) if self.pending_path.exists() else {}

    def _save_pending(self, pending: dict):
        self.pending_path.write_text(json.dumps(pending, indent=2), encoding="utf-8")

    async def context_changed(self) -> list[str]:
        """Queues a notice for every affected group, sends the queue, and returns one line per group."""
        pending = self._pending()
        for group_id, grant in load_grants(self.grants_path).items():
            last = self.ledger.last_evaluation(group_id)
            if grant.get("revoked") or last is None:
                continue
            try:
                changed = self.worker.inputs_fingerprint(last) != last["fingerprint"]
            except Exception:
                log.exception("could not recompute the inputs of %s; notifying", last["proposal_id"])
                changed = True
            if changed:
                message_id = str(uuid.uuid4())
                pending[group_id] = {"schema_version": "1", "message_id": message_id, "group_id": group_id,
                                     "type": "ContextChanged", "correlation_id": message_id,
                                     "proposal_id": last["proposal_id"],
                                     "context_revision": self.worker.source.context_revision()}
        self._save_pending(pending)
        return await self.send_pending()

    async def send_pending(self) -> list[str]:
        lines = []
        for group_id, message in self._pending().items():
            try:
                result = await self.coordinator.context_changed(message)
            except httpx.HTTPError:
                lines.append("Not sent to the group yet; your agent will retry.")
                continue
            pending = self._pending()
            pending.pop(group_id, None)
            self._save_pending(pending)
            if result.get("reevaluating"):
                lines.append(f"{result['group_title']}: re-evaluating the plan")
            elif result.get("asked_to_reopen"):
                lines.append(f"{result['group_title']}: conflicts with the agreed plan")
            elif "reevaluating" not in result:  # the coordinator refused the notice
                lines.append(result["detail"])
        return lines
