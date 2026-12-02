"""Durable private setup transcripts and group-to-chat links."""

import copy
import hashlib
import json
import re
import time
from pathlib import Path
from representative.json_files import write_json
from schemas.research import public_sources

DRAFT_ID = re.compile(r"[A-Za-z0-9]{1,32}")


class IntakeDrafts:
    """Persist owner-local setup turns and their links to groups without mutating shared state."""

    def __init__(self, directory: Path, owner_id: str):
        self.dir = directory
        self.owner_id = owner_id

    def transcript(self, draft_id: str) -> list[dict]:
        path = self.dir / f"{draft_id}.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def append(self, draft_id: str, entry: dict):
        with (self.dir / f"{draft_id}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    def link_group(self, group_id: str, draft_id: str):
        """Remember which setup chat created a group; the first link for a group stays."""
        links = self._links()
        if DRAFT_ID.fullmatch(draft_id) and group_id not in links:
            write_json(self.dir / "groups.json", {**links, group_id: draft_id})

    def _links(self) -> dict:
        path = self.dir / "groups.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def _planning_history(self, group_id: str) -> list[dict]:
        draft_id = self._links().get(group_id)
        history = [e for e in self.transcript(draft_id) if e["role"] in ("owner", "intake")] if draft_id else []
        return history if any(e["role"] == "owner" for e in history) else []

    def has_planning_chat(self, group_id: str) -> bool:
        return bool(self._planning_history(group_id))

    def planning_chat(self, group_id: str) -> list[dict]:
        """The owner's setup messages and the replies to them, as the setup chat shows them."""
        return [{"role": e["role"], "text": e["text"], "at": e.get("at"),
                 **({"parts": e["parts"]} if e.get("parts") else {}),
                 "sources": public_sources(e.get("sources", []))} for e in self._planning_history(group_id)]

    def seed_group(self, view: dict) -> dict:
        """Resume the private correction draft for this request revision without changing the group."""
        group = view["group"]
        draft_id = hashlib.sha256(f"{group['id']}:{group['request_revision']}:{group.get('research_revision', 0)}:{group.get('membership_revision', 0)}".encode()).hexdigest()[:24]
        history = self.transcript(draft_id)
        if not history:
            request = {**copy.deepcopy(group["request"]), "domain": group["domain"],
                       "invitees": [m["owner_id"] for m in group["members"] if m["owner_id"] != self.owner_id and not m.get("withdrawn")]}
            self.append(draft_id, {"role": "intake", "text": "What should change?", "request": request,
                                    "ready": True, "missing": [], "date_only": [], "at": time.time(),
                                    "source_group_id": group["id"], "request_revision": group["request_revision"],
                                    "proposal_version": group["current_version"]})
            history = self.transcript(draft_id)
        last = next(e for e in reversed(history) if e.get("request"))
        source = history[0]
        return {"draft_id": draft_id, "request": last["request"], "ready": last["ready"],
                "missing": last.get("missing", []), "reply": last["text"],
                "sources": public_sources(last.get("sources", [])),
                "entries": [e for e in history if e["role"] in ("owner", "intake")],
                "request_revision": source["request_revision"], "research_revision": group.get("research_revision", 0)}

    def latest(self, draft_id: str) -> dict | None:
        return next((e["request"] for e in reversed(self.transcript(draft_id)) if e.get("request")), None)
