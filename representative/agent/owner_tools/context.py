"""Per-turn owner tool state; all mutations still pass through OwnerWrites."""

from dataclasses import dataclass
import hashlib
import json
from zoneinfo import ZoneInfo

from representative.agent.conversation_state import ConversationState
from representative.agent.owner_writes import OwnerWrites
from representative.tools.personal_context import NextcloudContext


@dataclass
class OwnerToolTurn:
    """Bind personal tools to one authenticated owner's turn and durable result journal."""

    context: NextcloudContext
    writes: OwnerWrites
    state: ConversationState
    task: dict
    records: dict
    zone: ZoneInfo
    turn_id: str
    said: str
    changes: list[dict]
    rule_scope: str | None

    @property
    def domains(self):
        return self.writes.domains

    def operation(self, name, args):
        return f"{self.turn_id}:{name}:" + hashlib.sha256(json.dumps(args, sort_keys=True, default=str).encode()).hexdigest()[:16]

    def record(self, result: dict) -> dict:
        if result.get("pending"):
            target = result["confirm"].get("preference") or result["confirm"].get("before")
            self.changes[:] = [c for c in self.changes if not (c.get("pending") and
                (c["confirm"].get("preference") or c["confirm"].get("before"))["id"] == target["id"])]
        self.changes.append(result)
        self.state.put(f"turn:{self.turn_id}", {"changes": self.changes})
        saved_record = result.get("record")
        if result.get("saved") and isinstance(saved_record, dict):
            identity = saved_record.get("uid", saved_record.get("id"))
            if identity is not None:
                key = f"{result['kind']}:{identity}"
                self.records[key] = {**self.records.get(key, {}), **saved_record}
                self.task["focus"] = {"kind": result["kind"], "id": identity}
                self.state.put("records", {"records": self.records})
        if result.get("pending"):
            return {"saved": False, "waiting_for_owner_confirmation": True}
        return {"saved": result["saved"], **({"error": result["error"]} if "error" in result else {}),
                **({k: result["record"][k] for k in ("uid", "id") if k in result["record"]}
                   if result["saved"] and isinstance(result.get("record"), dict) else {})}
