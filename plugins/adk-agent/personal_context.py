"""The plug-in's own durable commitments and private evaluation records.

Uses only the participant contract and the owner's local files. Calendar writes are
atomic and verified; the evaluator never receives a writer.
"""

import hashlib
import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import icalendar
from schemas.probing import MAX_REQUESTS_PER_HOUR, numeric_probe_field


class ParticipantLedger:
    """Reserve disclosures durably before model work; replay only unchanged authorized answers."""

    def __init__(self, data_dir):
        self.path = data_dir / "participant_requests.sqlite"
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS requests (
                message_id TEXT PRIMARY KEY, digest TEXT, group_id TEXT, at REAL, request TEXT,
                status TEXT, answer TEXT, grant TEXT, context_revision TEXT)""")

    def reserve(self, request, grant, context_revision):
        digest = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        grant_text = json.dumps(grant, sort_keys=True)
        with sqlite3.connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT digest, status, answer, grant, context_revision, at FROM requests WHERE message_id = ?",
                             (request["message_id"],)).fetchone()
            if row and row[0] != digest:
                return {"refused": "message identity already refers to different terms"}
            if row and row[1] == "released" and row[3] == grant_text and row[4] == context_revision:
                return {"answer": json.loads(row[2])}
            if row and row[1] == "released":
                return {"pending": "owner context or sharing changed; send fresh checks"}
            if row and row[1] == "checking" and row[5] > time.time() - 120:
                return {"pending": "request already running; retry later"}
            count = db.execute("SELECT COUNT(*) FROM requests WHERE group_id = ? AND at > ?",
                               (request["group_id"], time.time() - 3600)).fetchone()[0]
            if row is None and count >= MAX_REQUESTS_PER_HOUR:
                return {"refused": "too many requests from this group in the last hour"}
            prior = [json.loads(r[0])["terms"] for r in db.execute(
                "SELECT request FROM requests WHERE group_id = ?", (request["group_id"],))]
            field = numeric_probe_field(request["fields"], request["terms"], prior)
            if field:
                return {"refused": f"too many proposals that differ only in {field}; further variants are not evaluated"}
            db.execute("INSERT OR REPLACE INTO requests VALUES (?, ?, ?, ?, ?, 'checking', NULL, ?, ?)",
                       (request["message_id"], digest, request["group_id"], time.time(), json.dumps(request),
                        grant_text, context_revision))
        return {}

    def finish(self, request, answer=None):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE requests SET status = ?, answer = ? WHERE message_id = ?",
                       ("released" if answer else "failed", json.dumps(answer), request["message_id"]))


def uid_for_group(group_id):
    return f"group-{hashlib.sha256(group_id.encode()).hexdigest()}@capstone.local"


class Commitments:
    def __init__(self, data_dir: Path):
        self.dir = data_dir
        self.path = data_dir / "commitments.sqlite"
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS commitments (group_id TEXT PRIMARY KEY, version INTEGER, event TEXT, status TEXT)")

    def status(self, group_id=None):
        with sqlite3.connect(self.path) as db:
            records = {r[0]: {"event": json.loads(r[1]), "status": r[2],
                               "detail": None if r[2] == "synced" else "Calendar sync needs attention; retrying automatically"}
                       for r in db.execute("SELECT group_id, event, status FROM commitments")}
        return records.get(group_id) if group_id else records

    def observe(self, view):
        from evaluator import proposal_window
        group = view["group"]
        if group["state"] != "Agreed":
            return
        proposal = next((p for p in view["proposals"] if p["id"] == group["current_proposal_id"]), None)
        if proposal is None or proposal.get("status") != "agreed":
            return
        digest = hashlib.sha256(json.dumps(proposal["terms"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        window = proposal_window(group["proposal_fields"], proposal["terms"])
        if window is None or digest != proposal["terms_digest"]:
            return
        event = {"uid": uid_for_group(group["id"]), "summary": group["title"], "start": window[0].isoformat(),
                 "end": window[1].isoformat(), "tentative": False, "group_id": group["id"],
                 "proposal_id": proposal["id"], "terms_digest": digest, "linked_group": True}
        with sqlite3.connect(self.path) as db:
            old = db.execute("SELECT version, event FROM commitments WHERE group_id = ?", (group["id"],)).fetchone()
            if old and (old[0] > proposal["version"] or json.loads(old[1]) == event):
                return
            db.execute("INSERT OR REPLACE INTO commitments VALUES (?, ?, ?, 'pending')",
                       (group["id"], proposal["version"], json.dumps(event)))

    async def reconcile(self, views):
        for view in views:
            self.observe(view)
        for group_id, record in self.status().items():
            if record["status"] == "synced":
                continue
            try:
                expected = record["event"]
                path = self.dir / "calendar.ics"
                before = path.read_bytes()
                calendar = icalendar.Calendar.from_ical(before)
                matches = [e for e in calendar.walk("VEVENT") if str(e.get("UID")) == expected["uid"]]
                if len(matches) > 1 or (matches and str(matches[0].get("X-CAPSTONE-GROUP-ID")) != group_id):
                    continue
                event = icalendar.Event()
                for key, value in (("UID", expected["uid"]), ("SUMMARY", expected["summary"]),
                                   ("DTSTART", datetime.fromisoformat(expected["start"]).astimezone(timezone.utc)),
                                   ("DTEND", datetime.fromisoformat(expected["end"]).astimezone(timezone.utc)),
                                   ("DTSTAMP", datetime.now(timezone.utc)), ("STATUS", "CONFIRMED"),
                                   ("TRANSP", "OPAQUE"), ("X-CAPSTONE-GROUP-ID", group_id),
                                   ("X-CAPSTONE-PROPOSAL-ID", expected["proposal_id"]),
                                   ("X-CAPSTONE-TERMS-DIGEST", expected["terms_digest"])):
                    event.add(key, value)
                calendar.subcomponents = [e for e in calendar.subcomponents if e not in matches]
                calendar.add_component(event)
                if path.read_bytes() != before:
                    continue
                temp = path.with_suffix(".ics.tmp")
                temp.write_bytes(calendar.to_ical())
                temp.replace(path)
                saved = icalendar.Calendar.from_ical(path.read_bytes())
                found = [e for e in saved.walk("VEVENT") if str(e.get("UID")) == expected["uid"]]
                if len(found) != 1 or found[0].to_ical() != event.to_ical():
                    continue
                with sqlite3.connect(self.path) as db:
                    db.execute("UPDATE commitments SET status = 'synced' WHERE group_id = ? AND event = ?",
                               (group_id, json.dumps(expected)))
            except (OSError, ValueError):
                continue


def committed_events(data_dir, start, end):
    """Read-only overlay of fully agreed terms, including an interrupted local calendar save."""
    path = data_dir / "commitments.sqlite"
    if not path.exists():
        return [], set()
    with sqlite3.connect(path) as db:
        rows = db.execute("SELECT group_id, event FROM commitments").fetchall()
    return [e for _, encoded in rows if (e := json.loads(encoded))
            and datetime.fromisoformat(e["start"]) < end and datetime.fromisoformat(e["end"]) > start], {r[0] for r in rows}


class PrivateEvidence:
    def __init__(self, data_dir):
        self.path = data_dir / "private_evaluations.sqlite"
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS evaluations (id INTEGER PRIMARY KEY, group_id TEXT, proposal_id TEXT, data TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS note_checks (id TEXT PRIMARY KEY, data TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS model_traces (id INTEGER PRIMARY KEY, group_id TEXT, proposal_id TEXT, kind TEXT, data TEXT)")

    def trace(self, request, kind, event):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO model_traces (group_id, proposal_id, kind, data) VALUES (?, ?, ?, ?)",
                       (request["group_id"], request["proposal_id"], kind, json.dumps(event)))

    def note_check(self, key, result=None):
        with sqlite3.connect(self.path) as db:
            if result is not None:
                db.execute("INSERT OR REPLACE INTO note_checks VALUES (?, ?)", (key, json.dumps(result)))
                return result
            row = db.execute("SELECT data FROM note_checks WHERE id = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def save(self, records, request, result):
        from evaluator import check_requirements, proposal_window
        prefs = records.preferences(request.get("domain"))
        by_id = {p["id"]: p for p in prefs}
        sources = []
        for check in result.get("rule_checks", check_requirements(prefs, request["terms"], request["fields"])):
            if check["status"] != "not_met":
                continue
            pref = by_id[check["preference_id"]]
            sources.append({"kind": "rule", "id": pref["id"], "title": pref["text"], "field": check["field"],
                            "description": f"Plan: {check['proposal_value']}; rule: {check['requirement']}",
                            "href": f"/groups/{quote(request['group_id'])}"})
        notes = {str(note["id"]): note for note in records.notes()}
        for citation in result.get("note_evidence", []):
            note = notes.get(citation["note_id"])
            if note:
                sources.append({"kind": "note", "id": str(note["id"]), "title": note["title"],
                                "field": citation["field"], "quote": citation["quote"], "description": citation["quote"],
                                "href": f"/groups/{quote(request['group_id'])}"})
        window = proposal_window(request["fields"], request["terms"])
        for event in records.events_between(*window, group_id=request["group_id"]) if window else []:
            sources.append({"kind": "calendar", "id": event.get("uid", ""), "title": event["summary"],
                            "description": f"{event['start']} – {event['end']}",
                            "start": event["start"], "end": event["end"], "tentative": event["tentative"],
                            "href": f"/groups/{quote(request['group_id'])}"})
        saved = {"proposal_id": request["proposal_id"], "proposal_version": request["proposal_version"],
                 "verdict": result["verdict"], "reasons": result["reasons"], "sources": sources,
                 "evaluated_at": datetime.now(timezone.utc).isoformat(), "changes": [],
                 "context_revision": records.revision(), "rule_checks": result.get("rule_checks", []),
                 "rule_assessments": result.get("rule_assessments", []), "note_checks": result.get("note_checks", [])}
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO evaluations (group_id, proposal_id, data) VALUES (?, ?, ?)",
                       (request["group_id"], request["proposal_id"], json.dumps(saved)))

    def get(self, group_id, proposal_id=None):
        with sqlite3.connect(self.path) as db:
            row = db.execute("SELECT data FROM evaluations WHERE group_id = ? AND (? IS NULL OR proposal_id = ?) "
                             "ORDER BY id DESC LIMIT 1", (group_id, proposal_id, proposal_id)).fetchone()
        return json.loads(row[0]) if row else None
