"""Evaluation-time citations stored in the owner's runtime, never in a shared response."""

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote


NOTE_CONFLICT = "note_conflict"
NOTE_CHOICES = ("allow", "keep")


def input_references(preferences: list[dict], notes: list[dict], events: list[dict]) -> list[dict]:
    """Reference the inputs that were read, without storing a second copy of private note contents."""
    references = []

    def add(kind, identifier, title, href, record):
        digest = hashlib.sha256(json.dumps(record, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        references.append({"kind": kind, "id": str(identifier), "title": title, "hash": digest, "href": href})

    for preference in preferences:
        add("rule", preference["id"], preference["text"],
            "/rules", preference)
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
            db.execute("CREATE TABLE IF NOT EXISTS owner_questions (id TEXT PRIMARY KEY, saved TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS finished_steps (id TEXT PRIMARY KEY, saved TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS model_traces (id INTEGER PRIMARY KEY, group_id TEXT, proposal_id TEXT, kind TEXT, saved TEXT)")

    def trace(self, request, kind, messages):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO model_traces (group_id, proposal_id, kind, saved) VALUES (?, ?, ?, ?)",
                       (request["group_id"], request["proposal_id"], kind, json.dumps(messages)))

    @staticmethod
    def terms_key(request: dict) -> str:
        return hashlib.sha256(json.dumps(request["terms"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @staticmethod
    def judgment_context(request: dict) -> dict:
        return {key: request.get(key) for key in ("group_purpose", "fields", "domain")}

    def ask(self, request: dict, question: str, field: str | None, fingerprint: str) -> dict:
        digest = self.terms_key(request)
        normalized = " ".join(question.casefold().split()).rstrip("?.!")
        context = json.dumps(self.judgment_context(request), sort_keys=True, separators=(",", ":"))
        key = hashlib.sha256(f"{request['group_id']}|{digest}|{field or ''}|{fingerprint}|{context}|{normalized}".encode()).hexdigest()[:24]
        with sqlite3.connect(self.path) as db:
            for old_key, raw in db.execute("SELECT id, saved FROM owner_questions").fetchall():
                old = json.loads(raw)
                if (old_key != key and old["status"] == "pending" and old["group_id"] == request["group_id"]
                        and old.get("kind") != NOTE_CONFLICT
                        and old["terms_digest"] == digest and old["field"] == field):
                    old["status"] = "superseded"
                    db.execute("UPDATE owner_questions SET saved = ? WHERE id = ?", (json.dumps(old), old_key))
            row = db.execute("SELECT saved FROM owner_questions WHERE id = ?", (key,)).fetchone()
            if row:
                saved = json.loads(row[0])
                if saved["status"] == "pending":
                    saved.update(proposal_id=request["proposal_id"], request=request, fingerprint=fingerprint, question=question)
                    db.execute("UPDATE owner_questions SET saved = ? WHERE id = ?", (json.dumps(saved), key))
                return saved
            saved = {"id": key, "group_id": request["group_id"], "proposal_id": request["proposal_id"],
                     "terms_digest": digest, "field": field, "question": question, "status": "pending",
                     "fingerprint": fingerprint, "request": request, "answer": None}
            db.execute("INSERT INTO owner_questions VALUES (?, ?)", (key, json.dumps(saved)))
        return saved

    def ask_choice(self, request: dict, key: str, question: str, field: str):
        """Asks whether a note that conflicts with a requested value is acceptable this time.

        The choice binds to the group, the note passage and the requested value, so a revised time or
        version of the plan keeps it and an edited note or request asks again. A group has one open
        question at a time.
        """
        with sqlite3.connect(self.path) as db:
            self._settle(db, request["group_id"], key)
            row = db.execute("SELECT saved FROM owner_questions WHERE id = ?", (key,)).fetchone()
            saved = json.loads(row[0]) if row else {"id": key, "kind": NOTE_CONFLICT, "group_id": request["group_id"],
                                                    "field": field, "status": "pending", "fingerprint": None,
                                                    "answer": None}
            if saved["status"] != "answered":
                saved.update(status="pending", proposal_id=request["proposal_id"], request=request,
                             terms_digest=self.terms_key(request), question=question)
                db.execute("INSERT OR REPLACE INTO owner_questions VALUES (?, ?)", (key, json.dumps(saved)))

    def settle_choices(self, group_id: str):
        """Withdraws a group's open note questions once a check no longer needs the owner to answer them."""
        with sqlite3.connect(self.path) as db:
            self._settle(db, group_id, None)

    @staticmethod
    def _settle(db, group_id: str, keep: str | None):
        for old_key, raw in db.execute("SELECT id, saved FROM owner_questions").fetchall():
            old = json.loads(raw)
            if (old_key != keep and old["status"] == "pending" and old.get("kind") == NOTE_CONFLICT
                    and old["group_id"] == group_id):
                old["status"] = "superseded"
                db.execute("UPDATE owner_questions SET saved = ? WHERE id = ?", (json.dumps(old), old_key))

    def choice(self, key: str) -> str | None:
        with sqlite3.connect(self.path) as db:
            row = db.execute("SELECT saved FROM owner_questions WHERE id = ?", (key,)).fetchone()
        saved = json.loads(row[0]) if row else {}
        return saved.get("answer") if saved.get("status") == "answered" else None

    def choices(self, group_id: str) -> list[dict]:
        return sorted(({k: q[k] for k in ("id", "field", "answer")} for q in self.questions(group_id, False)
                       if q.get("kind") == NOTE_CONFLICT and q["status"] == "answered"), key=lambda q: q["id"])

    def questions(self, group_id: str | None = None, pending_only: bool = True) -> list[dict]:
        with sqlite3.connect(self.path) as db:
            rows = [json.loads(row[0]) for row in db.execute("SELECT saved FROM owner_questions")]
        return [q for q in rows if (group_id is None or q["group_id"] == group_id)
                and (not pending_only or q["status"] == "pending")]

    def answer(self, question_id: str, text: str):
        with sqlite3.connect(self.path) as db:
            row = db.execute("SELECT saved FROM owner_questions WHERE id = ?", (question_id,)).fetchone()
            if row is None:
                raise ValueError("This question is unavailable")
            saved = json.loads(row[0])
            if saved["status"] == "answered" and saved["answer"] != text:
                raise ValueError("This question already has an answer")
            saved.update(status="answered", answer=text)
            db.execute("UPDATE owner_questions SET saved = ? WHERE id = ?", (json.dumps(saved), question_id))
        return saved

    def answers(self, request: dict, fingerprint: str) -> list[dict]:
        digest = self.terms_key(request)
        return [{k: q[k] for k in ("field", "question", "answer")} for q in self.questions(request["group_id"], False)
                if q["status"] == "answered" and q["terms_digest"] == digest and q["fingerprint"] == fingerprint
                and self.judgment_context(q["request"]) == self.judgment_context(request)]

    def answers_revision(self) -> str:
        answers = sorted((q["id"], q["answer"]) for q in self.questions(pending_only=False)
                         if q["status"] == "answered")
        return hashlib.sha256(json.dumps(answers).encode()).hexdigest()[:16]

    def finished_step(self, key: str, result: dict | None = None) -> dict | None:
        """Saves or reads the result of a completed model step: the main evaluation or one note check."""
        with sqlite3.connect(self.path) as db:
            if result is not None:
                db.execute("INSERT OR REPLACE INTO finished_steps VALUES (?, ?)", (key, json.dumps(result)))
                return result
            row = db.execute("SELECT saved FROM finished_steps WHERE id = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def get(self, group_id: str, proposal_id: str | None = None) -> dict | None:
        where, args = "group_id = ?", [group_id]
        if proposal_id is not None:
            where, args = where + " AND proposal_id = ?", [*args, proposal_id]
        with sqlite3.connect(self.path) as db:
            row = db.execute(f"SELECT saved FROM private_evaluations WHERE {where} ORDER BY id DESC LIMIT 1", args).fetchone()
        return json.loads(row[0]) if row else None

    def save(self, request, answer, preferences, notes, events, fingerprint, check_preferences):
        from representative.a2a_adapter.worker import proposal_window
        from schemas.notes import grounded_note_fields, note_reasons
        references = input_references(preferences, notes, events)
        checks = answer.get("_rule_checks") or check_preferences(preferences, request["terms"], request.get("domain"))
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
                            "description": f"Plan: {check['proposal_value']}. Your rule: {check['requirement']}",
                            "href": "/rules"})
        notes = {str(n["id"]): n for n in notes}
        for citation in answer.get("note_evidence", []):
            note = notes.get(str(citation.get("note_id")))
            field = citation.get("field")
            passage = citation.get("quote")
            if note is None or field not in grounded_note_fields(list(notes.values()), [citation], request["fields"]):
                continue
            if note_reasons(request["fields"], {field})[0] not in reasons:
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
                 "request": request, "fingerprint": fingerprint, "status": "evaluated",
                 "rule_checks": checks, "rule_assessments": answer.get("_rule_assessments", []),
                 "note_checks": answer.get("_note_checks", [])}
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
