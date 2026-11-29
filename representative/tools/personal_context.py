"""Read-only calendar and notes from Nextcloud, plus the local preferences store.

Same interface as PersonaFiles (profile, preferences, notes, events_between, context_revision), so the
coordination worker does not depend on which source is active. It holds no write methods.
"""

import hashlib
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from representative.tools import calendar, preferences
from representative.tools.nextcloud import CalendarReader, NotesReader


class NextcloudContext:
    def __init__(self, profile: dict, calendar_reader: CalendarReader, preferences_path: Path,
                 notes_reader: NotesReader | None = None, commitments=None):
        self._profile = profile
        self._calendar = calendar_reader
        self._preferences_path = preferences_path
        self._notes = notes_reader
        self._commitments = commitments
        self.judgment_revision = None
        self._note_cache = {}

    def set_commitments(self, reader):
        self._commitments = reader

    def profile(self) -> dict:
        return self._profile

    def preferences(self) -> list[dict]:
        return preferences.load(self._preferences_path)["preferences"]

    def context_revision(self) -> str:
        """Changes whenever the calendar, preferences, or notes change."""
        revision = preferences.load(self._preferences_path)["revision"]
        notes = json.dumps(self.notes(), sort_keys=True)
        commitments = self._commitments.revision() if self._commitments else ""
        judgments = self.judgment_revision() if self.judgment_revision else ""
        return hashlib.sha256(f"{self._calendar.ctag()}|{revision}|{notes}|{commitments}|{judgments}".encode()).hexdigest()[:16]

    def notes(self) -> list[dict]:
        if self._notes is None:
            return []
        notes = []
        for n in sorted(self._notes.list(), key=lambda n: str(n["id"])):
            key = (str(n["id"]), n.get("etag"), n["title"])
            note = self._note_cache.get(key) if n.get("etag") else None
            if note is None:
                note = {"id": str(n["id"]), "title": n["title"], "content": self._notes.get(n["id"])["content"]}
            notes.append((key, note))
        self._note_cache = dict(notes)
        return [note for _, note in notes]

    def events_between(self, start: datetime, end: datetime) -> list[dict]:
        events = calendar.events_between(self._calendar.calendar(), start, end, ZoneInfo(self._profile["timezone"]))
        if self._commitments:
            # A saved agreement is busy immediately, including while its calendar write is retried.
            linked = self._commitments.events_between(start, end)
            groups = self._commitments.group_ids()
            events = [e for e in events if e.get("group_id") not in groups] + linked
        return sorted(events, key=lambda e: (e["start"], e.get("uid", "")))
