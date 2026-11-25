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
                 notes_reader: NotesReader | None = None):
        self._profile = profile
        self._calendar = calendar_reader
        self._preferences_path = preferences_path
        self._notes = notes_reader

    def profile(self) -> dict:
        return self._profile

    def preferences(self) -> list[dict]:
        return preferences.load(self._preferences_path)["preferences"]

    def context_revision(self) -> str:
        """Changes whenever the calendar, preferences, or notes change."""
        revision = preferences.load(self._preferences_path)["revision"]
        notes = json.dumps(self.notes(), sort_keys=True)
        return hashlib.sha256(f"{self._calendar.ctag()}|{revision}|{notes}".encode()).hexdigest()[:16]

    def notes(self) -> list[dict]:
        if self._notes is None:
            return []
        return [{"id": str(n["id"]), "title": n["title"], "content": self._notes.get(n["id"])["content"]}
                for n in sorted(self._notes.list(), key=lambda n: str(n["id"]))]

    def events_between(self, start: datetime, end: datetime) -> list[dict]:
        return calendar.events_between(self._calendar.calendar(), start, end, ZoneInfo(self._profile["timezone"]))
