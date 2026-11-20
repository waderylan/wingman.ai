"""Read-only personal context from Nextcloud and the local preferences store.

Same interface as PersonaFiles (profile, preferences, events_between, context_revision), so the
coordination worker does not depend on which source is active. It holds no write methods.
"""

import hashlib
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from representative.tools import calendar, preferences
from representative.tools.nextcloud import CalendarReader


class NextcloudContext:
    def __init__(self, profile: dict, calendar_reader: CalendarReader, preferences_path: Path):
        self._profile = profile
        self._calendar = calendar_reader
        self._preferences_path = preferences_path

    def profile(self) -> dict:
        return self._profile

    def preferences(self) -> list[dict]:
        return preferences.load(self._preferences_path)["preferences"]

    def context_revision(self) -> str:
        """Changes whenever the calendar or the preferences change."""
        revision = preferences.load(self._preferences_path)["revision"]
        return hashlib.sha256(f"{self._calendar.ctag()}|{revision}".encode()).hexdigest()[:16]

    def events_between(self, start: datetime, end: datetime) -> list[dict]:
        return calendar.events_between(self._calendar.calendar(), start, end, ZoneInfo(self._profile["timezone"]))
