"""The plug-in's own durable request ledger and private model records.

Uses only the participant contract and the owner's local files.
"""

import hashlib
import json
import sqlite3
import time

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


class PrivateEvidence:
    def __init__(self, data_dir):
        self.path = data_dir / "private_evaluations.sqlite"
        with sqlite3.connect(self.path) as db:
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
