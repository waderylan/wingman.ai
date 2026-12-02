"""The under-the-hood inspector, on only when the service config sets "inspect": what this owner's own
representative did for a chat turn, a setup turn or a group, read from this owner's state directory. Rows carry
timings, models, token counts, outcomes and rejection reasons; never prompts, messages, notes or rule text."""

import json
import sqlite3
import time
from datetime import datetime
from pathlib import Path

CALL_FIELDS = ("purpose", "operation", "model", "provider", "seconds", "prompt_tokens", "completion_tokens", "cause")


class Inspector:
    def __init__(self, data_dir: Path):
        self.ledger = data_dir / "model_calls.jsonl"
        self.intake_dir = data_dir / "intake"
        self.chat_transcript = data_dir / "chat_transcript.jsonl"
        self.searches = data_dir / "web_search.sqlite"

    @staticmethod
    def _lines(path: Path) -> list[dict]:
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def calls(self, **match) -> list[dict]:
        """Finished model attempts whose ledger metadata has every given value."""
        return [{"kind": "model", "at": e["at"], "status": e.get("outcome"), **{k: e.get(k) for k in CALL_FIELDS}}
                for e in self._lines(self.ledger)
                if e.get("event") == "outcome" and all(e.get(k) == v for k, v in match.items())]

    def _search_rows(self, start: float, end: float) -> list[dict]:
        if not self.searches.exists():
            return []
        with sqlite3.connect(self.searches) as db:
            saved = [json.loads(row[0]) for row in db.execute("SELECT saved FROM research_attempts")]
        rows = []
        for attempt in saved:
            finished = datetime.fromisoformat(attempt["retrieved_at"]).timestamp()
            started = datetime.fromisoformat(attempt.get("started_at", attempt["retrieved_at"])).timestamp()
            if not start <= started <= end:
                continue
            arguments = attempt.get("arguments", {})
            rows.append({"kind": "search", "at": finished, "status": attempt["status"],
                         "seconds": round(finished - started, 3) if "started_at" in attempt else None,
                         "query": arguments.get("query") if attempt["tool"] == "tavily_search" else None,
                         "pages": len(arguments.get("urls", [])) if attempt["tool"] == "tavily_extract" else None,
                         "results": len(attempt.get("sources", [])), "cached": attempt.get("cache", False)})
        return rows

    def turn(self, operation_id: str, draft_id: str | None = None) -> list[dict]:
        """One chat or setup turn: its model calls, rejected answers with their reasons, and web searches."""
        entries = self._lines(self.intake_dir / f"{draft_id}.jsonl" if draft_id else self.chat_transcript)
        mine = [e for e in entries if e.get("operation_id") == operation_id]
        if not mine:
            return []
        start = min(e["at"] for e in mine)
        replies = [e["at"] for e in mine if e["role"] in ("intake", "representative")]
        end = max(replies) if replies else time.time()
        rows = self.calls(operation=operation_id)
        rows += [{"kind": "rejected", "at": e["at"], "reasons": [e["error"]]} for e in mine if e["role"] == "rejection"]
        rows += self._search_rows(start, end)
        return sorted(rows, key=lambda row: row["at"])

    def group(self, group_id: str) -> list[dict]:
        return self.calls(group_id=group_id)


class RelayInspector(Inspector):
    """A connected account's inspector: a relayed chat turn is one `a2a` row per relay ledger entry, with the raw
    A2A request and reply as JSON text; New group turns read as a hosted account's do; the account has no
    representative model calls for a group, since its agent's models are not visible to this app."""

    def __init__(self, data_dir: Path):
        super().__init__(data_dir)
        self.relay_ledger = data_dir / "relay_ledger.jsonl"

    def turn(self, operation_id: str, draft_id: str | None = None) -> list[dict]:
        if draft_id:
            return super().turn(operation_id, draft_id)
        return [{"kind": "a2a", **{k: row[k] for k in ("at", "seconds", "status", "agent", "request", "reply")}}
                for row in self._lines(self.relay_ledger) if row["operation_id"] == operation_id]

    def group(self, group_id: str) -> list[dict]:
        return []
