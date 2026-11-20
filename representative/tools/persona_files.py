"""Read-only data source over a persona directory (data/personas/<id>/).

Calendars are written against the anchor week starting Monday 2030-01-07. `shift_weeks`
moves every event by whole weeks, keeping its local time in its own timezone.
"""

import hashlib
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import icalendar
import recurring_ical_events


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
        return digest.hexdigest()[:16]

    def events_between(self, start: datetime, end: datetime) -> list[dict]:
        """Events overlapping [start, end), with `blocks` false for transparent events."""
        zone = ZoneInfo(self.profile()["timezone"])
        calendar = icalendar.Calendar.from_ical((self.dir / "calendar.ics").read_bytes())
        margin = timedelta(days=1)
        occurrences = recurring_ical_events.of(calendar).between(
            start - self.shift - margin, end - self.shift + margin)
        events = []
        for event in occurrences:
            if str(event.get("STATUS", "")).upper() == "CANCELLED":
                continue
            ev_start = _as_datetime(event.start, zone) + self.shift
            ev_end = _as_datetime(event.end, zone) + self.shift
            if ev_start < end and ev_end > start:
                events.append({
                    "summary": str(event.get("SUMMARY", "")),
                    "start": ev_start.isoformat(),
                    "end": ev_end.isoformat(),
                    "blocks": str(event.get("TRANSP", "OPAQUE")).upper() != "TRANSPARENT",
                })
        return sorted(events, key=lambda e: e["start"])


def _as_datetime(value, zone: ZoneInfo) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=zone)
    if isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=zone)
    raise ValueError(f"unsupported calendar time {value!r}")
