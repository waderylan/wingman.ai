"""Probing limits: a durable log of every coordination request this copy received, and the rules
that refuse a request from that history and the owner's grant alone.

No rule reads the owner's records, so a refusal says nothing about them. Limits per group:
- at most MAX_REQUESTS_PER_HOUR requests of any type;
- a RequestContext item must be in the grant, and after MAX_REFUSED_CONTEXT refused RequestContext
  messages, every later one is refused until the owner resets the lockout for that group;
- at most MAX_NUMERIC_VALUES distinct values of one numeric term among proposals that are otherwise
  identical, which bounds how far repeated proposals can narrow a threshold such as a budget cap.
"""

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


class RequestLedger:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("""CREATE TABLE IF NOT EXISTS requests (
            id INTEGER PRIMARY KEY, group_id TEXT, at REAL, type TEXT, request TEXT, outcome TEXT,
            reason TEXT, fingerprint TEXT)""")
        self.db.execute("CREATE TABLE IF NOT EXISTS lockout_resets (group_id TEXT, after_id INTEGER)")
        self.db.commit()

    def _rows(self, where: str, *args) -> list[sqlite3.Row]:
        return self.db.execute(f"SELECT group_id, at, type, request, outcome, reason, fingerprint FROM requests "
                               f"WHERE {where} ORDER BY id", args).fetchall()

    def refusal(self, request: dict, grant: dict | None) -> str | None:
        """Why this request is refused, or None if it may be answered."""
        if not grant or grant.get("revoked"):
            return NO_GRANT
        group = request["group_id"]
        if len(self._rows("group_id = ? AND at > ?", group, time.time() - 3600)) >= MAX_REQUESTS_PER_HOUR:
            return RATE_LIMITED
        if request["type"] == "RequestContext":
            if self.locked(group):
                return LOCKED
            return None if operation(request) in grant["operations"] else NOT_PERMITTED
        return self._numeric_probe(request)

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
