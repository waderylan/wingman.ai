"""Owner-local durable calendar synchronization of exact, fully agreed group terms.

The coordinator owner API supplies trusted views. This owner path alone holds a writer;
the coordination worker receives only CommitmentReader, which can consult saved plans.
"""

import asyncio
import hashlib
import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from representative.a2a_adapter.worker import proposal_window
from representative.tools.calendar import group_uid
from representative.tools.nextcloud import describe, single_event


class CommitmentReader:
    def __init__(self, path: Path):
        self.path = path

    def events_between(self, start: datetime, end: datetime) -> list[dict]:
        with sqlite3.connect(self.path) as db:
            records = [json.loads(r[0]) for r in db.execute("SELECT desired FROM commitments")]
        return [e for e in records if datetime.fromisoformat(e["start"]) < end
                and datetime.fromisoformat(e["end"]) > start]

    def revision(self) -> str:
        with sqlite3.connect(self.path) as db:
            rows = db.execute("SELECT group_id, desired FROM commitments ORDER BY group_id").fetchall()
        return hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:16]

    def group_ids(self) -> set[str]:
        with sqlite3.connect(self.path) as db:
            return {r[0] for r in db.execute("SELECT group_id FROM commitments")}


class AgreedCommitments:
    def __init__(self, path: Path, calendar_writer, after=None, owner_id: str | None = None):
        self.path = Path(path)
        self.calendar = calendar_writer
        self.after = after
        self.owner_id = owner_id
        self._lock = threading.Lock()
        self._sync_lock = asyncio.Lock()
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS commitments (
                group_id TEXT PRIMARY KEY, version INTEGER NOT NULL, desired TEXT NOT NULL,
                previous TEXT, status TEXT NOT NULL, detail TEXT)""")

    def _db(self):
        return sqlite3.connect(self.path, timeout=15)

    def readonly(self) -> CommitmentReader:
        return CommitmentReader(self.path)

    def title_for(self, group: dict) -> str:
        def names(members):
            values = [member["name"] for member in members]
            return " and ".join(values) if len(values) < 3 else ", ".join(values[:-1]) + " and " + values[-1]
        members = group.get("members", [])
        if not self.owner_id or not members or not group.get("domain_title"):
            return group["title"]
        original = f"{group['domain_title']} with {names([m for m in members if m.get('role') != 'organizer'])}"
        if group["title"] != original:
            return group["title"]
        return f"{group['domain_title']} with {names([m for m in members if m['owner_id'] != self.owner_id])}"

    def status(self, group_id: str | None = None):
        with self._db() as db:
            rows = db.execute("SELECT group_id, desired, status, detail FROM commitments").fetchall()
        statuses = {gid: {"status": status, "detail": detail, "event": json.loads(event)}
                    for gid, event, status, detail in rows}
        return statuses.get(group_id) if group_id is not None else statuses

    def events_between(self, start: datetime, end: datetime) -> list[dict]:
        statuses = self.status()
        return [{**event, "calendar_sync": statuses[event["group_id"]]["status"], "repeats": False,
                 "etag": None} for event in self.readonly().events_between(start, end)]

    def observe(self, view: dict) -> bool:
        """Persists an agreed current version; reopening and drafts preserve the saved commitment."""
        group = view["group"]
        if group["state"] != "Agreed":
            return False
        proposal = next((p for p in view["proposals"] if p["id"] == group["current_proposal_id"]), None)
        if not proposal or proposal.get("status") != "agreed":
            return False
        window = proposal_window(group["proposal_fields"], proposal["terms"])
        digest = hashlib.sha256(json.dumps(proposal["terms"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if window is None or digest != proposal["terms_digest"]:
            return False
        event = single_event(group_uid(group["id"]), self.title_for(group), *window, False).events[0]
        for key, value in (("GROUP-ID", group["id"]), ("PROPOSAL-ID", proposal["id"]), ("TERMS-DIGEST", digest)):
            event.add(f"X-CAPSTONE-{key}", value)
        desired = describe(event)
        with self._lock, self._db() as db:
            old = db.execute("SELECT version, desired, previous, status FROM commitments WHERE group_id = ?",
                             (group["id"],)).fetchone()
            if old and (old[0] > proposal["version"] or json.loads(old[1]) == desired):
                return False
            previous = None
            if old:
                candidates = [json.loads(old[1])]
                if old[2]:
                    prior = json.loads(old[2])
                    candidates += prior if isinstance(prior, list) else [prior]
                previous = json.dumps(candidates)
            db.execute("INSERT OR REPLACE INTO commitments VALUES (?, ?, ?, ?, 'pending', ?)",
                       (group["id"], proposal["version"], json.dumps(desired), previous,
                        "Saving the agreed plan to your calendar"))
        return True

    def _save_one(self, group_id: str, desired: dict, previous: list[dict] | dict | None):
        cal = single_event(desired["uid"], desired["summary"], datetime.fromisoformat(desired["start"]),
                           datetime.fromisoformat(desired["end"]), False)
        for key, value in (("GROUP-ID", desired["group_id"]), ("PROPOSAL-ID", desired["proposal_id"]),
                           ("TERMS-DIGEST", desired["terms_digest"])):
            cal.events[0].add(f"X-CAPSTONE-{key}", value)
        try:
            self.calendar.sync_group(cal, previous)
            status, detail = "synced", None
        except Exception:
            # Never return network bodies, credentials, or arbitrary record contents to the app.
            status, detail = "pending", "Calendar sync needs attention; retrying automatically"
        with self._lock, self._db() as db:
            db.execute("UPDATE commitments SET status = ?, detail = ? WHERE group_id = ? AND desired = ?",
                       (status, detail, group_id, json.dumps(desired)))

    async def reconcile(self, views: list[dict]) -> dict:
        """Run from the owner background loop; retries durable pending work after restarts."""
        async with self._sync_lock:
            changed = any([self.observe(view) for view in views])
            if changed and self.after:
                await self.after()  # changed calendar inputs are visible before network writes
            with self._db() as db:
                rows = db.execute("SELECT group_id, desired, previous FROM commitments WHERE status != 'synced'").fetchall()
            for group_id, desired, previous in rows:
                await asyncio.to_thread(self._save_one, group_id, json.loads(desired),
                                        json.loads(previous) if previous else None)
            return self.status()
