"""Probing limits: a durable log of every coordination request this copy received, and the rules
that refuse a request from that history and the owner's grant alone.

No rule reads the owner's records, so a refusal says nothing about them. Limits per group:
- at most MAX_REQUESTS_PER_HOUR requests of any type;
- a RequestContext item must be in the grant, and after MAX_REFUSED_CONTEXT refused RequestContext
  messages, every later one is refused until the owner resets the lockout for that group;
- at most MAX_NUMERIC_VALUES distinct values of one numeric term among proposals that are otherwise
  identical, which bounds how far repeated proposals can narrow a threshold such as a budget cap.
"""

import hashlib
import json
import sqlite3
import time
from pathlib import Path

MAX_REQUESTS_PER_HOUR = 30
MAX_REFUSED_CONTEXT = 3
MAX_NUMERIC_VALUES = 3

NO_GRANT = "no active grant for this group"
RATE_LIMITED = "too many requests from this group in the last hour"
NOT_PERMITTED = "not permitted by the owner's grant for this group"
LOCKED = "too many refused requests from this group; context requests are no longer answered"
NUMERIC_PROBE = "too many proposals that differ only in {field}; further variants are not evaluated"


def operation(request: dict) -> str:
    return "availability" if request["item"] == "availability" else f"limit:{request['field']}"


def payload_digest(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


class RequestLedger:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("""CREATE TABLE IF NOT EXISTS requests (
            id INTEGER PRIMARY KEY, group_id TEXT, at REAL, type TEXT, request TEXT, outcome TEXT,
            reason TEXT, fingerprint TEXT)""")
        self.db.execute("CREATE TABLE IF NOT EXISTS lockout_resets (group_id TEXT, after_id INTEGER)")
        self.db.execute("""CREATE TABLE IF NOT EXISTS released_answers (
            sender TEXT NOT NULL, message_id TEXT NOT NULL, digest TEXT NOT NULL,
            answer TEXT NOT NULL, grant_digest TEXT NOT NULL, context_revision TEXT NOT NULL,
            fingerprint TEXT, PRIMARY KEY (sender, message_id))""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS refused_requests (
            sender TEXT NOT NULL, message_id TEXT NOT NULL, digest TEXT NOT NULL,
            reason TEXT NOT NULL, PRIMARY KEY (sender, message_id))""")
        self.db.commit()

    def _rows(self, where: str, *args) -> list[sqlite3.Row]:
        return self.db.execute(f"SELECT group_id, at, type, request, outcome, reason, fingerprint FROM requests "
                               f"WHERE {where} ORDER BY id", args).fetchall()

    def refusal(self, request: dict, grant: dict | None, *, replay: bool = False) -> str | None:
        """Why this request is refused, or None if it may be answered."""
        if not grant or grant.get("revoked"):
            return NO_GRANT
        group = request["group_id"]
        if not replay and len(self._rows("group_id = ? AND at > ?", group, time.time() - 3600)) >= MAX_REQUESTS_PER_HOUR:
            return RATE_LIMITED
        if request["type"] == "RequestContext":
            if self.locked(group):
                return LOCKED
            return None if operation(request) in grant["operations"] else NOT_PERMITTED
        if "verdict" not in grant["operations"]:
            return NOT_PERMITTED
        return None if replay else self._numeric_probe(request)

    def released_answer(self, sender: str, message_id: str) -> dict | None:
        row = self.db.execute("SELECT digest, answer, grant_digest, context_revision, fingerprint "
                              "FROM released_answers WHERE sender = ? AND message_id = ?",
                              (sender, message_id)).fetchone()
        if row is None:
            return None
        return {"digest": row[0], "answer": json.loads(row[1]), "grant_digest": row[2],
                "context_revision": row[3], "fingerprint": row[4]}

    def refused_request(self, sender: str, message_id: str) -> dict | None:
        row = self.db.execute("SELECT digest, reason FROM refused_requests WHERE sender = ? AND message_id = ?",
                              (sender, message_id)).fetchone()
        return {"digest": row[0], "reason": row[1]} if row else None

    def record_refusal(self, sender: str, request: dict, reason: str):
        """Transport redelivery is one logical refusal, including across restarts."""
        with self.db:
            if self.released_answer(sender, request["message_id"]) or self.refused_request(sender, request["message_id"]):
                return
            self.db.execute("INSERT INTO refused_requests (sender,message_id,digest,reason) VALUES (?,?,?,?)",
                            (sender, request["message_id"], payload_digest(request), reason))
            self.db.execute("INSERT INTO requests (group_id,at,type,request,outcome,reason) VALUES (?,?,?,?,?,?)",
                            (request["group_id"], time.time(), request["type"], json.dumps(request), "refused", reason))

    def record_release(self, sender: str, request: dict, answer: dict, grant: dict,
                       fingerprint: str | None):
        """Persist the released projection and its single disclosure count atomically."""
        with self.db:
            self.db.execute("INSERT INTO released_answers "
                            "(sender, message_id, digest, answer, grant_digest, context_revision, fingerprint) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (sender, request["message_id"], payload_digest(request), json.dumps(answer),
                             payload_digest(grant), answer["context_revision"], fingerprint))
            self.db.execute("INSERT INTO requests (group_id, at, type, request, outcome, fingerprint) "
                            "VALUES (?, ?, ?, ?, 'released', ?)",
                            (request["group_id"], time.time(), request["type"], json.dumps(request), fingerprint))

    def locked(self, group_id: str) -> bool:
        """True after MAX_REFUSED_CONTEXT refused RequestContext messages since the owner last reset the lockout."""
        (after,) = self.db.execute("SELECT COALESCE(MAX(after_id), 0) FROM lockout_resets WHERE group_id = ?",
                                   (group_id,)).fetchone()
        (refused,) = self.db.execute("SELECT COUNT(*) FROM requests WHERE group_id = ? AND id > ? AND "
                                     "type = 'RequestContext' AND outcome = 'refused'", (group_id, after)).fetchone()
        return refused >= MAX_REFUSED_CONTEXT

    def locked_groups(self) -> list[str]:
        groups = [r[0] for r in self.db.execute("SELECT DISTINCT group_id FROM requests ORDER BY group_id")]
        return [g for g in groups if self.locked(g)]

    def reset_lockout(self, group_id: str):
        """Owner action: earlier refusals no longer count toward the lockout; the refusals stay in the log."""
        self.db.execute("INSERT INTO lockout_resets (group_id, after_id) "
                        "SELECT ?, COALESCE(MAX(id), 0) FROM requests", (group_id,))
        self.db.commit()

    def _numeric_probe(self, request: dict) -> str | None:
        terms = request["terms"]
        answered = [json.loads(r[3])["terms"] for r in self._rows(
            "group_id = ? AND type = 'EvaluateProposal' AND outcome = 'released'", request["group_id"])]
        for field in (f["name"] for f in request["fields"] if f["type"] == "number"):
            others = {k: v for k, v in terms.items() if k != field}
            values = {t.get(field) for t in answered if {k: v for k, v in t.items() if k != field} == others}
            if terms.get(field) not in values and len(values) >= MAX_NUMERIC_VALUES:
                return NUMERIC_PROBE.format(field=field)
        return None

    def record(self, request: dict, outcome: str, reason: str | None = None, fingerprint: str | None = None):
        self.db.execute("INSERT INTO requests (group_id, at, type, request, outcome, reason, fingerprint) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (request["group_id"], time.time(), request["type"], json.dumps(request), outcome, reason,
                         fingerprint))
        self.db.commit()

    def last_evaluation(self, group_id: str) -> dict | None:
        """The last EvaluateProposal answered for the group, with the fingerprint of the inputs it used."""
        rows = self._rows("group_id = ? AND type = 'EvaluateProposal' AND outcome = 'released'", group_id)
        return {**json.loads(rows[-1][3]), "fingerprint": rows[-1][6]} if rows else None

    def refused(self) -> list[dict]:
        """Refused requests, newest first, for the owner page."""
        return [{"group_id": r[0], "at": r[1], "type": r[2], "reason": r[5], "asked": _asked(json.loads(r[3]))}
                for r in reversed(self._rows("outcome = 'refused'"))]


def _asked(request: dict) -> str:
    if request["type"] == "RequestContext":
        return operation(request)
    return f"evaluate version {int(request['proposal_version'])}"
