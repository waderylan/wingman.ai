"""Owner-local task state and idempotent conversation turns."""

import hashlib
import json
import sqlite3
from pathlib import Path


class ConversationState:
    def __init__(self, path: Path):
        self.path = path
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS turns (id TEXT PRIMARY KEY, digest TEXT NOT NULL, result TEXT)")
            if "input" not in {row[1] for row in db.execute("PRAGMA table_info(turns)")}:
                db.execute("ALTER TABLE turns ADD COLUMN input TEXT")
            db.execute("CREATE TABLE IF NOT EXISTS operations (id TEXT PRIMARY KEY, value TEXT NOT NULL, result TEXT)")

    def connect(self):
        return sqlite3.connect(self.path, timeout=15)

    def get(self, key: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT value FROM tasks WHERE id = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else {}

    def put(self, key: str, value: dict):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO tasks VALUES (?, ?)", (key, json.dumps(value)))

    def begin(self, operation_id: str, text: str) -> tuple[bool, dict | None]:
        digest = hashlib.sha256(text.encode()).hexdigest()
        with self.connect() as db:
            row = db.execute("SELECT digest, result FROM turns WHERE id = ?", (operation_id,)).fetchone()
            if row and row[0] != digest:
                raise ValueError("This message identifier already belongs to another message")
            if row:
                return False, json.loads(row[1]) if row[1] else None
            db.execute("INSERT INTO turns (id, digest, result, input) VALUES (?, ?, NULL, ?)", (operation_id, digest, text))
        return True, None

    def finish(self, operation_id: str, result: dict):
        with self.connect() as db:
            db.execute("UPDATE turns SET result = ? WHERE id = ?", (json.dumps(result), operation_id))

    def pending_turns(self) -> list[str]:
        with self.connect() as db:
            return [row[0] for row in db.execute("SELECT id FROM turns WHERE result IS NULL")]

    def turn_text(self, key: str) -> str | None:
        with self.connect() as db:
            row = db.execute("SELECT input FROM turns WHERE id = ?", (key,)).fetchone()
        return row[0] if row else None

    def operation(self, key: str, value: dict | None = None) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT value, result FROM operations WHERE id = ?", (key,)).fetchone()
            if row:
                saved = json.loads(row[0])
                if value is not None and saved != value:
                    raise ValueError("A pending operation has different terms")
                return {"value": saved, "result": json.loads(row[1]) if row[1] else None}
            if value is not None:
                db.execute("INSERT INTO operations VALUES (?, ?, NULL)", (key, json.dumps(value)))
        return None

    def complete_operation(self, key: str, result: dict):
        with self.connect() as db:
            db.execute("UPDATE operations SET result = ? WHERE id = ?", (json.dumps(result), key))

    def retry_operation(self, key: str, value: dict):
        """Journal a fresh send after a definitive rejection, before calling the source."""
        with self.connect() as db:
            db.execute("UPDATE operations SET value = ?, result = NULL WHERE id = ?", (json.dumps(value), key))

    def pending_operations(self) -> list[tuple[str, dict]]:
        with self.connect() as db:
            return [(key, json.loads(value)) for key, value in
                    db.execute("SELECT id, value FROM operations WHERE result IS NULL")]


def history_message(entry: dict) -> dict:
    content = entry.get("text") or ""
    results = [{k: change[k] for k in ("saved", "pending", "kind", "action", "title", "record", "thread_id")
                if k in change} for change in entry.get("changes", [])]
    if results:
        content += "\nRecorded results: " + json.dumps(results)
    if entry.get("links"):
        content += "\nGroup references: " + json.dumps(entry["links"])
    return {"role": "user" if entry["role"] == "owner" else "assistant",
            "content": content or "No change is recorded."}
