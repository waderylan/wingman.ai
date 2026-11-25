"""Evaluation-time citations stored in the owner's runtime, never in a shared response."""

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote


def input_references(preferences: list[dict], notes: list[dict], events: list[dict]) -> list[dict]:
    """Reference the inputs that were read, without storing a second copy of private note contents."""
    references = []

    def add(kind, identifier, title, href, record):
        digest = hashlib.sha256(json.dumps(record, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        references.append({"kind": kind, "id": str(identifier), "title": title, "hash": digest, "href": href})

    for preference in preferences:
        add("rule", preference["id"], preference["text"],
            f"/rules?type={quote(preference.get('domain') or 'all')}", preference)
    for note in notes:
        add("note", note["id"], note["title"], f"/notes/{quote(str(note['id']), safe='')}", note)
    for event in events:
        uid = event.get("uid", "")
        # Repeating occurrences share a UID; each occurrence in the checked window is a separate input.
        add("calendar", f"{uid}#{event['start']}", event["summary"],
            f"/calendar?date={quote(event['start'])}&event={quote(uid)}", event)
    return sorted(references, key=lambda r: (r["kind"], r["id"]))


def input_changes(before: list[dict], after: list[dict]) -> list[dict]:
    earlier = {(r["kind"], r["id"]): r for r in before}
    current = {(r["kind"], r["id"]): r for r in after}
    changes = []
    for key in sorted(earlier.keys() | current.keys()):
        old, new = earlier.get(key), current.get(key)
        if old == new:
            continue
        reference = new or old
        changes.append({**{k: reference[k] for k in ("kind", "id", "title", "href")},
                        "change": "added" if old is None else "removed" if new is None else "changed",
                        "before": old, "after": new})
    return changes


class PrivateEvidence:
    def __init__(self, path: Path):
        self.path = path
        with sqlite3.connect(path) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS private_evaluations (
                id INTEGER PRIMARY KEY, group_id TEXT NOT NULL, proposal_id TEXT NOT NULL, saved TEXT NOT NULL)""")

    def get(self, group_id: str, proposal_id: str | None = None) -> dict | None:
        where, args = "group_id = ?", [group_id]
        if proposal_id is not None:
            where, args = where + " AND proposal_id = ?", [*args, proposal_id]
        with sqlite3.connect(self.path) as db:
            row = db.execute(f"SELECT saved FROM private_evaluations WHERE {where} ORDER BY id DESC LIMIT 1", args).fetchone()
        return json.loads(row[0]) if row else None

    def save(self, request, answer, preferences, notes, events, fingerprint, check_preferences):
        from representative.a2a_adapter.worker import proposal_window
        references = input_references(preferences, notes, events)
        checks = check_preferences(preferences, request["terms"], request.get("domain"))
        preferences = {p["id"]: p for p in preferences}
        reasons = answer["reasons"]
        sources = []
        for check in checks:
            category = "hard_requirement" if check["kind"] == "hard" else "soft_preference"
            if check["status"] != "not_met" or not any(
                    r["category"] == category and r.get("field") == check["field"] for r in reasons):
                continue
            pref = preferences[check["preference_id"]]
            sources.append({"kind": "rule", "id": pref["id"], "title": pref["text"], "field": check["field"],
                            "description": f"Plan: {check['proposal_value']}; rule: {check['requirement']}",
                            "href": f"/rules?type={quote(pref.get('domain') or 'all')}"})
        notes = {str(n["id"]): n for n in notes}
        for citation in answer.get("note_evidence", []):
            note = notes.get(str(citation.get("note_id")))
            field = citation.get("field")
            passage = citation.get("quote")
            if note is None or not isinstance(passage, str) or not passage.strip() or passage not in note["content"]:
                continue
            if not any(r["category"] == "hard_requirement" and r.get("field") == field for r in reasons):
                continue
            sources.append({"kind": "note", "id": str(note["id"]), "title": note["title"], "field": field,
                            "quote": passage, "description": passage,
                            "href": f"/notes/{quote(str(note['id']), safe='')}"})
        window = proposal_window(request["fields"], request["terms"])
        if window and any(r["category"] in ("schedule_conflict", "tentative_conflict") for r in reasons):
            for event in events:
                sources.append({"kind": "calendar", "id": event.get("uid", ""), "title": event["summary"],
                                "description": f"{event['start']} – {event['end']}",
                                "start": event["start"], "end": event["end"], "tentative": event["tentative"],
                                "href": f"/calendar?date={quote(event['start'])}&event={quote(event.get('uid', ''))}"})
        previous = self.get(request["group_id"])
        before = {(s["kind"], s["id"]): s for s in (previous or {}).get("sources", [])}
        after = {(s["kind"], s["id"]): s for s in sources}
        changed = []
        if previous:
            for key in before.keys() | after.keys():
                if before.get(key) != after.get(key):
                    changed.append({"kind": key[0], "id": key[1], "before": before.get(key), "after": after.get(key)})
        saved = {"proposal_id": request["proposal_id"], "proposal_version": request["proposal_version"],
                 "verdict": answer["verdict"], "reasons": reasons, "sources": sources,
                 "evaluated_at": datetime.now(timezone.utc).isoformat(), "changes": changed,
                 "input_references": references,
                 "request": request, "fingerprint": fingerprint, "status": "evaluated"}
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO private_evaluations (group_id, proposal_id, saved) VALUES (?, ?, ?)",
                       (request["group_id"], request["proposal_id"], json.dumps(saved)))

    def mark(self, request: dict, status: str):
        with sqlite3.connect(self.path) as db:
            row = db.execute("SELECT id, saved FROM private_evaluations WHERE group_id = ? AND proposal_id = ? "
                             "ORDER BY id DESC LIMIT 1", (request["group_id"], request["proposal_id"])).fetchone()
            if row:
                saved = json.loads(row[1])
                saved["status"] = status
                db.execute("UPDATE private_evaluations SET saved = ? WHERE id = ?", (json.dumps(saved), row[0]))
