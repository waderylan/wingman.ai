"""Read-only data source over a persona directory (data/personas/<id>/).

Calendars are written against the anchor week starting Monday 2030-01-07. `shift_weeks`
moves every event by whole weeks, keeping its local time in its own timezone.
"""

import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import icalendar

from representative.tools import calendar


class PersonaFiles:
    def __init__(self, persona_dir: Path, shift_weeks: int = 0):
        self.dir = Path(persona_dir)
        self.shift = timedelta(weeks=shift_weeks)

    def profile(self) -> dict:
        return json.loads((self.dir / "profile.json").read_text(encoding="utf-8"))

    def preferences(self) -> list[dict]:
        return json.loads((self.dir / "preferences.json").read_text(encoding="utf-8"))

    def context_revision(self) -> str:
        digest = hashlib.sha256()
        for name in ("preferences.json", "calendar.ics"):
            digest.update((self.dir / name).read_bytes())
        for note in self.notes():
            digest.update(json.dumps(note, sort_keys=True).encode())
        return digest.hexdigest()[:16]

    def notes(self) -> list[dict]:
        return [{"id": p.stem, "title": p.stem, "content": p.read_text(encoding="utf-8")}
                for p in sorted((self.dir / "notes").glob("*.md"))]

    def events_between(self, start: datetime, end: datetime) -> list[dict]:
        ics = icalendar.Calendar.from_ical((self.dir / "calendar.ics").read_bytes())
        return calendar.events_between(ics, start, end, ZoneInfo(self.profile()["timezone"]), self.shift)
