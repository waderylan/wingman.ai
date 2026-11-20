"""One owner's Nextcloud account: calendar over CalDAV and notes over the Notes API v1.

Every request uses that owner's app password. Writes are verified by reading the record back
from Nextcloud; a write whose outcome is unknown is reconciled before it is tried again.
"""

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import quote

import httpx
import icalendar

DAV = "{DAV:}"
CALDAV = "{urn:ietf:params:xml:ns:caldav}"
CALENDAR_QUERY = """<?xml version="1.0"?>
<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
  <d:prop><d:getetag/><c:calendar-data/></d:prop>
  <c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT"/></c:comp-filter></c:filter>
</c:calendar-query>"""
CTAG_QUERY = """<?xml version="1.0"?>
<d:propfind xmlns:d="DAV:" xmlns:cs="http://calendarserver.org/ns/"><d:prop><cs:getctag/></d:prop></d:propfind>"""
NOTES = "/index.php/apps/notes/api/v1/notes"


class WriteError(Exception):
    """The write was not saved, or what Nextcloud holds afterwards differs from what was written."""


@dataclass(frozen=True)
class NextcloudAccount:
    url: str
    user: str
    app_password: str

    def client(self) -> httpx.Client:
        return httpx.Client(base_url=self.url.rstrip("/"), auth=(self.user, self.app_password), timeout=15.0)


class CalendarReader:
    """The owner's default calendar ("personal")."""

    def __init__(self, account: NextcloudAccount):
        self.http = account.client()
        self.path = f"/remote.php/dav/calendars/{quote(account.user)}/personal/"

    def objects(self) -> list[dict]:
        """Every calendar object: href, etag, and the parsed iCalendar."""
        response = self.http.request("REPORT", self.path, content=CALENDAR_QUERY,
                                     headers={"Depth": "1", "Content-Type": "application/xml"})
        response.raise_for_status()
        found = []
        for item in ET.fromstring(response.content).iter(f"{DAV}response"):
            data = item.find(f".//{CALDAV}calendar-data")
            if data is not None and data.text:
                found.append({"href": item.findtext(f"{DAV}href"), "etag": item.findtext(f".//{DAV}getetag"),
                              "ical": icalendar.Calendar.from_ical(data.text)})
        return found

    def calendar(self) -> icalendar.Calendar:
        """All events merged into one calendar, so recurrence overrides meet their series."""
        merged = icalendar.Calendar()
        for obj in self.objects():
            for component in obj["ical"].subcomponents:
                merged.add_component(component)
        return merged

    def ctag(self) -> str:
        response = self.http.request("PROPFIND", self.path, content=CTAG_QUERY,
                                     headers={"Depth": "0", "Content-Type": "application/xml"})
        response.raise_for_status()
        return ET.fromstring(response.content).findtext(".//{http://calendarserver.org/ns/}getctag") or ""


def single_event(uid: str, summary: str, start: datetime, end: datetime, blocks: bool) -> icalendar.Calendar:
    event = icalendar.Event()
    event.add("uid", uid)
    event.add("dtstamp", datetime.now(timezone.utc))
    event.add("dtstart", start)
    event.add("dtend", end)
    event.add("summary", summary)
    event.add("transp", "OPAQUE" if blocks else "TRANSPARENT")
    return wrap(event)


def wrap(event: icalendar.Event) -> icalendar.Calendar:
    cal = icalendar.Calendar()
    cal.add("prodid", "-//Capstone representative//EN")
    cal.add("version", "2.0")
    cal.add_component(event)
    cal.add_missing_timezones()
    return cal


def describe(event: icalendar.Event) -> dict:
    return {"uid": str(event["UID"]), "summary": str(event.get("SUMMARY", "")),
            "start": event.start.isoformat(), "end": event.end.isoformat(),
            "blocks": str(event.get("TRANSP", "OPAQUE")).upper() != "TRANSPARENT"}


class CalendarWriter(CalendarReader):
    """Owner-write access. Used only on the owner chat path and by seeding."""

    def _get(self, href: str) -> icalendar.Event | None:
        response = self.http.get(href)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return icalendar.Calendar.from_ical(response.content).events[0]

    def _put(self, href: str, cal: icalendar.Calendar, precondition: dict) -> httpx.Response | None:
        try:
            return self.http.put(href, content=cal.to_ical(),
                                 headers={"Content-Type": "text/calendar; charset=utf-8", **precondition})
        except httpx.TimeoutException:
            return None

    def _verified(self, href: str, expected: icalendar.Event) -> dict:
        stored = self._get(href)
        if stored is None or describe(stored) != describe(expected):
            raise WriteError("Nextcloud does not hold the event as written")
        return describe(stored)

    def create(self, cal: icalendar.Calendar) -> dict:
        """Creates the event in `cal` at a href derived from its UID; a repeated create of the same UID is a no-op."""
        event = cal.events[0]
        href = f"{self.path}{quote(str(event['UID']))}.ics"
        response = self._put(href, cal, {"If-None-Match": "*"})
        if response is None and self._get(href) is None:  # outcome unknown: reconcile, then retry once
            response = self._put(href, cal, {"If-None-Match": "*"})
        if response is not None and response.status_code not in (201, 204, 412):
            raise WriteError(f"Nextcloud refused the event (HTTP {response.status_code})")
        return self._verified(href, event)

    def update(self, uid: str, changes: dict) -> dict:
        """Changes summary, start, end, or blocks of one non-recurring event, if it is unchanged since read."""
        obj = next((o for o in self.objects() if any(str(e.get("UID")) == uid for e in o["ical"].events)), None)
        if obj is None:
            raise WriteError(f"no event with uid {uid}")
        events = obj["ical"].events
        if len(events) > 1 or any(k in events[0] for k in ("RRULE", "RDATE")):
            raise WriteError("this event repeats; changing a repeating event from chat is not supported")
        event = events[0]
        for key, prop in (("summary", "SUMMARY"), ("start", "DTSTART"), ("end", "DTEND")):
            if key in changes:
                event.pop(prop, None)
                event.add(prop, changes[key])
        if "blocks" in changes:
            event.pop("TRANSP", None)
            event.add("TRANSP", "OPAQUE" if changes["blocks"] else "TRANSPARENT")
        if not event.start < event.end:
            raise WriteError("the event must end after it starts")
        event.pop("DTSTAMP", None)
        event.add("DTSTAMP", datetime.now(timezone.utc))
        sequence = int(event.pop("SEQUENCE", 0)) + 1
        event.add("SEQUENCE", sequence)
        response = self._put(obj["href"], obj["ical"], {"If-Match": obj["etag"]})
        if response is None:
            stored = self._get(obj["href"])
            if stored is None or int(stored.get("SEQUENCE", 0)) != sequence:
                raise WriteError("the update timed out and Nextcloud does not hold it; nothing was changed")
        elif response.status_code == 412:
            raise WriteError("the event changed since it was read; read the calendar again")
        elif response.status_code not in (201, 204):
            raise WriteError(f"Nextcloud refused the update (HTTP {response.status_code})")
        return self._verified(obj["href"], event)


class Notes:
    """Owner notes. Used only on the owner chat path and by seeding."""

    def __init__(self, account: NextcloudAccount):
        self.http = account.client()

    def list(self) -> list[dict]:
        response = self.http.get(NOTES, params={"exclude": "content"})
        response.raise_for_status()
        return [{k: n[k] for k in ("id", "title", "category", "modified")} for n in response.json()]

    def get(self, note_id: int) -> dict:
        response = self.http.get(f"{NOTES}/{note_id}")
        if response.status_code == 404:
            raise WriteError(f"no note with id {note_id}")
        response.raise_for_status()
        return {k: response.json()[k] for k in ("id", "title", "category", "content", "etag")}

    def _verified(self, note_id: int, content: str) -> dict:
        stored = self.get(note_id)
        if stored["content"] != content:
            raise WriteError("Nextcloud does not hold the note as written")
        return {k: stored[k] for k in ("id", "title", "content")}

    def create(self, title: str, content: str, category: str = "") -> dict:
        try:
            response = self.http.post(NOTES, json={"title": title, "content": content, "category": category})
        except httpx.TimeoutException:
            same = [n for n in self.list() if n["title"] == title and self.get(n["id"])["content"] == content]
            if not same:
                raise WriteError("creating the note timed out and Nextcloud does not hold it; nothing was saved")
            return self._verified(same[0]["id"], content)
        if response.status_code != 200:
            raise WriteError(f"Nextcloud refused the note (HTTP {response.status_code})")
        return self._verified(response.json()["id"], content)

    def update(self, note_id: int, content: str) -> dict:
        current = self.get(note_id)
        try:
            response = self.http.put(f"{NOTES}/{note_id}", json={"content": content},
                                     headers={"If-Match": f'"{current["etag"]}"'})
        except httpx.TimeoutException:
            return self._verified(note_id, content)
        if response.status_code == 412:
            raise WriteError("the note changed since it was read; read it again")
        if response.status_code != 200:
            raise WriteError(f"Nextcloud refused the note update (HTTP {response.status_code})")
        return self._verified(note_id, content)
