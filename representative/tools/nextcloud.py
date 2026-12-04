"""One owner's Nextcloud account: calendar over CalDAV and notes over the Notes API v1.

Every request uses that owner's app password. Writes are verified by reading the record back
from Nextcloud; a write whose outcome is unknown is reconciled before it is tried again.
"""

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from time import sleep
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
import icalendar
import recurring_ical_events

from representative.tools.calendar import WEEKDAYS, as_datetime, group_metadata, is_tentative, repeat_of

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
BUSY = (423, 500, 503)  # a locked record or database; the write may or may not have been saved
RETRY_DELAYS = (1.0, 3.0)


class WriteError(Exception):
    """The write was not saved, or what Nextcloud holds afterwards differs from what was written."""


class Stale(WriteError):
    """The record changed since the owner read it; nothing was written."""


class WriteRejected(WriteError):
    """The source explicitly rejects a creation without saving a record; owner retry is safe."""


class MissingRecord(WriteError):
    """The owner's account has no such record."""


def send_write(send, landed) -> httpx.Response | None:
    """Sends one write, at most three times. A timeout (or `send` returning None) or a busy answer leaves the outcome
    unknown, so `landed()` reads Nextcloud before each new attempt and the write is sent again only if it is not held.

    Returns Nextcloud's last answer, or None once Nextcloud holds the write; the caller still verifies the record.
    Any other answer, including 412, is returned at once. Raises WriteError if the last attempt timed out unsaved.
    """
    for attempt in range(1 + len(RETRY_DELAYS)):
        if attempt:
            sleep(RETRY_DELAYS[attempt - 1])
        try:
            response = send()
        except httpx.TimeoutException:
            response = None
        if response is not None and response.status_code not in BUSY:
            return response
        if landed():
            return None
    if response is None:
        raise WriteError("Nextcloud did not answer and does not hold the change; nothing was saved")
    return response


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


def single_event(uid: str, summary: str, start: datetime, end: datetime, tentative: bool,
                 repeat: dict | None = None) -> icalendar.Calendar:
    """One calendar object holding one event, or one weekly series when `repeat` is given."""
    # Fixed offsets have no IANA name for TZID; UTC preserves their instant on round trips.
    if start.tzinfo is not None and not isinstance(start.tzinfo, ZoneInfo):
        start = start.astimezone(timezone.utc)
    if end.tzinfo is not None and not isinstance(end.tzinfo, ZoneInfo):
        end = end.astimezone(timezone.utc)
    event = icalendar.Event()
    event.add("uid", uid)
    event.add("dtstamp", datetime.now(timezone.utc))
    event.add("summary", summary)
    set_tentative(event, tentative)
    place(event, start, end, repeat)
    return wrap(event)


def place(event: icalendar.Event, start, end, repeat: dict | None):
    """Sets the event's times and repeat. A series starts on its first matching weekday."""
    for prop in ("DTSTART", "DTEND", "DURATION", "RRULE"):
        event.pop(prop, None)
    if repeat:
        wanted = [WEEKDAYS.index(d) for d in repeat["days"]]
        shift = timedelta(days=min((d - start.weekday()) % 7 for d in wanted))
        start, end = start + shift, end + shift
        rule = {"FREQ": ["WEEKLY"], "BYDAY": repeat["days"]}
        if repeat["until"]:
            last = date.fromisoformat(repeat["until"])
            if last < (start.date() if isinstance(start, datetime) else start):
                raise WriteError("the repeat ends before its first occurrence")
            if isinstance(start, datetime):
                close = datetime.combine(last, time(23, 59, 59), start.tzinfo)
                last = close.astimezone(timezone.utc) if start.tzinfo else close
            rule["UNTIL"] = [last]
        event.add("rrule", rule)
    event.add("dtstart", start)
    event.add("dtend", end)


def series_times(event: icalendar.Event, start: datetime, end: datetime) -> tuple[datetime, datetime]:
    """A series keeps its first date: a new start and end set the time of day and length of every occurrence."""
    first = event.start
    if not isinstance(first, datetime):
        raise WriteError("the times of an all-day repeating event can't be changed here")
    zone = first.tzinfo or start.tzinfo
    first = datetime.combine(first.date(), start.astimezone(zone).time(), zone)
    return first, first + (end - start)


def set_tentative(event: icalendar.Event, tentative: bool):
    for prop in ("STATUS", "TRANSP"):
        event.pop(prop, None)
    event.add("STATUS", "TENTATIVE" if tentative else "CONFIRMED")
    event.add("TRANSP", "TRANSPARENT" if tentative else "OPAQUE")


def wrap(event: icalendar.Event) -> icalendar.Calendar:
    cal = icalendar.Calendar()
    cal.add("prodid", "-//Capstone representative//EN")
    cal.add("version", "2.0")
    cal.add_component(event)
    cal.add_missing_timezones()
    return cal


def edit_rule(events: list) -> dict | None:
    """The repeat rule of a series this app can edit: one event with no changed occurrences. Else None."""
    first = events[0]
    return repeat_of(first) if len(events) == 1 and not any(k in first for k in ("RDATE", "EXDATE")) else None


def describe(event: icalendar.Event) -> dict:
    repeat = repeat_of(event)
    return {"uid": str(event["UID"]), "summary": str(event.get("SUMMARY", "")),
            "start": event.start.isoformat(), "end": event.end.isoformat(), "tentative": is_tentative(event),
            **({"repeat": repeat} if repeat else {}), **group_metadata(event)}


class CalendarWriter(CalendarReader):
    """Owner-write access. Used only by the owner write path (agent/owner_writes.py) and by seeding."""

    def get(self, uid: str) -> dict | None:
        for obj in self.objects():
            for event in obj["ical"].events:
                if str(event["UID"]) == uid:
                    return {**describe(event), "etag": obj["etag"]}
        return None

    def events(self, start: datetime, end: datetime, zone) -> list[dict]:
        """Occurrences overlapping [start, end) for the owner's calendar view, in `zone`, each with its object's ETag;
        a repeating event's occurrences are marked, and carry its `repeat` rule when the app can edit the series."""
        found = []
        for obj in self.objects():
            repeats = len(obj["ical"].events) > 1 or any(k in e for e in obj["ical"].events for k in ("RRULE", "RDATE"))
            margin = timedelta(days=1)
            for event in recurring_ical_events.of(obj["ical"]).between(start - margin, end + margin):
                if str(event.get("STATUS", "")).upper() == "CANCELLED":
                    continue
                ev_start, ev_end = (as_datetime(t, zone).astimezone(zone) for t in (event.start, event.end))
                if ev_start >= end or ev_end <= start:
                    continue
                found.append({"uid": str(event["UID"]), "summary": str(event.get("SUMMARY", "")),
                              "start": ev_start.isoformat(), "end": ev_end.isoformat(),
                              "tentative": is_tentative(event), "repeats": repeats, "repeat": edit_rule(obj["ical"].events),
                              "etag": obj["etag"], **group_metadata(event)})
        return sorted(found, key=lambda e: e["start"])

    def _get(self, href: str) -> icalendar.Event | None:
        response = self.http.get(href)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return icalendar.Calendar.from_ical(response.content).events[0]

    def _put(self, href: str, cal: icalendar.Calendar, precondition: dict) -> httpx.Response | None:
        return self.http.put(href, content=cal.to_ical(),
                             headers={"Content-Type": "text/calendar; charset=utf-8", **precondition})

    def _holds(self, href: str, expected: icalendar.Event) -> bool:
        stored = self._get(href)
        return stored is not None and describe(stored) == describe(expected)

    def _verified(self, href: str, expected: icalendar.Event) -> dict:
        if not self._holds(href, expected):
            raise WriteError("Nextcloud does not hold the event as written")
        return describe(expected)

    def create(self, cal: icalendar.Calendar) -> dict:
        """Creates the event in `cal` at a href derived from its UID; a repeated create of the same UID is a no-op."""
        event = cal.events[0]
        href = f"{self.path}{quote(str(event['UID']))}.ics"
        response = send_write(lambda: self._put(href, cal, {"If-None-Match": "*"}), lambda: self._get(href) is not None)
        if response is not None and response.status_code not in (201, 204, 412):
            raise WriteError(f"Nextcloud refused the event (HTTP {response.status_code})")
        return self._verified(href, event)

    def sync_group(self, cal: icalendar.Calendar, previous: list[dict] | dict | None = None) -> dict:
        """Owner path only: reconcile one stable group resource, with a conditional verified write."""
        event = cal.events[0]
        expected = describe(event)
        uid = expected["uid"]
        objects = [o for o in self.objects() if any(str(e.get("UID")) == uid for e in o["ical"].events)]
        if not objects:
            return self.create(cal)
        if len(objects) != 1 or len(objects[0]["ical"].events) != 1:
            raise Stale("More than one calendar record uses this plan's identifier")
        obj = objects[0]
        current = describe(obj["ical"].events[0])
        def matches(record):
            if not record:
                return False
            times = ("start", "end")
            return ({k: v for k, v in current.items() if k not in times} ==
                    {k: v for k, v in record.items() if k not in times} and
                    all(datetime.fromisoformat(current[k]) == datetime.fromisoformat(record[k]) for k in times))

        if matches(expected):
            return current  # includes reconciliation after an uncertain PUT
        prior = previous if isinstance(previous, list) else [previous]
        if not any(matches(record) for record in prior):
            raise Stale("The linked calendar event changed. Review it before syncing the agreed plan")
        response = send_write(lambda: self._put(obj["href"], cal, {"If-Match": obj["etag"]}),
                              lambda: self._holds(obj["href"], event))
        if response is not None and response.status_code == 412:
            raise Stale("The calendar changed while saving the agreed plan; it will be checked again")
        if response is not None and response.status_code not in (201, 204):
            raise WriteError(f"Nextcloud refused the agreed plan (HTTP {response.status_code})")
        return self._verified(obj["href"], event)

    def _object(self, uid: str, etag: str | None) -> dict:
        """The calendar object of one event or series, checked against the ETag the owner saw."""
        obj = next((o for o in self.objects() if any(str(e.get("UID")) == uid for e in o["ical"].events)), None)
        if obj is None:
            raise WriteError(f"no event with uid {uid}")
        if group_metadata(obj["ical"].events[0]):
            raise WriteError("This event belongs to an agreed group plan. Open the group to change it")
        if etag and etag != obj["etag"]:
            raise Stale("the event changed since it was read")
        return obj

    def update(self, uid: str, changes: dict, etag: str | None = None) -> dict:
        """Changes summary, start, end, repeat, or tentative of one event or whole series, if it is unchanged since read.

        A series keeps its first date: its start and end (given together) set the time of day and length of every
        occurrence. A series with changed occurrences or another repeat pattern is refused.
        """
        obj = self._object(uid, etag)
        events = obj["ical"].events
        event = events[0]
        repeating = len(events) > 1 or any(k in event for k in ("RRULE", "RDATE"))
        if repeating and edit_rule(events) is None:
            raise WriteError("this repeating event has changed occurrences or an unusual pattern; it can't be edited here")
        if "summary" in changes:
            event.pop("SUMMARY", None)
            event.add("SUMMARY", changes["summary"])
        if {"start", "end", "repeat"} & set(changes):
            repeat = changes["repeat"] if "repeat" in changes else edit_rule(events)
            start, end = changes.get("start", event.start), changes.get("end", event.end)
            if repeat and "RRULE" in event and ("start" in changes or "end" in changes):
                if "start" not in changes or "end" not in changes:
                    raise WriteError("give both start and end to change the time of a repeating event")
                start, end = series_times(event, start, end)
            place(event, start, end, repeat)
        if "tentative" in changes:
            set_tentative(event, changes["tentative"])
        if not event.start < event.end:
            raise WriteError("the event must end after it starts")
        event.pop("DTSTAMP", None)
        event.add("DTSTAMP", datetime.now(timezone.utc))
        sequence = int(event.pop("SEQUENCE", 0)) + 1
        event.add("SEQUENCE", sequence)
        def landed():
            stored = self._get(obj["href"])
            return stored is not None and int(stored.get("SEQUENCE", 0)) == sequence
        response = send_write(lambda: self._put(obj["href"], obj["ical"], {"If-Match": obj["etag"]}), landed)
        if response is not None and response.status_code == 412:
            raise Stale("the event changed since it was read; read the calendar again")
        if response is not None and response.status_code not in (201, 204):
            raise WriteError(f"Nextcloud refused the update (HTTP {response.status_code})")
        return self._verified(obj["href"], event)

    def delete(self, uid: str, etag: str | None = None) -> dict:
        """Deletes one event, or a whole series with any changed occurrences, if unchanged since read; verified by reading it back."""
        obj = self._object(uid, etag)
        gone = describe(obj["ical"].events[0])
        response = send_write(lambda: self.http.delete(obj["href"], headers={"If-Match": obj["etag"]}),
                              lambda: self._get(obj["href"]) is None)
        if response is not None and response.status_code == 412:
            raise Stale("the event changed since it was read; read the calendar again")
        if response is not None and response.status_code not in (200, 204, 404):
            raise WriteError(f"Nextcloud refused the delete (HTTP {response.status_code})")
        if self._get(obj["href"]) is not None:
            raise WriteError("Nextcloud still holds the event")
        return gone


class NotesReader:
    """Read-only access to one owner's notes."""

    def __init__(self, account: NextcloudAccount):
        self.http = account.client()
        self.files_path = f"/remote.php/dav/files/{quote(account.user)}/"

    def list(self) -> list[dict]:
        response = self.http.get(NOTES, params={"exclude": "content"})
        response.raise_for_status()
        return [{k: n[k] for k in ("id", "title", "category", "modified", "etag") if k in n} for n in response.json()]

    def get(self, note_id: int) -> dict:
        note = self.find(note_id)
        if note is None:
            raise MissingRecord(f"no note with id {note_id}")
        return note

    def find(self, note_id: int) -> dict | None:
        response = self.http.get(f"{NOTES}/{note_id}")
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return {k: response.json()[k] for k in ("id", "title", "category", "content", "etag")}


class Notes(NotesReader):
    """Owner-authorized note writes, verified against Nextcloud."""

    def __init__(self, account: NextcloudAccount):
        super().__init__(account)
        self.dav = account.client()

    def _file(self, note_id):
        note = self.get(note_id)
        settings = self.http.get("/index.php/apps/notes/api/v1/settings")
        settings.raise_for_status()
        folders = [settings.json()["notesPath"], note["category"]]
        parts = [part for folder in folders for part in folder.split("/") if part]
        if any(part in (".", "..") for part in parts):
            raise WriteError("The note folder is invalid")
        folder = self.files_path + "/".join(quote(part, safe="") for part in parts) + "/"
        body = '<d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns"><d:prop><d:getetag/><oc:fileid/></d:prop></d:propfind>'
        response = self.dav.request("PROPFIND", folder, content=body,
                                     headers={"Content-Type": "application/xml", "Depth": "1"})
        response.raise_for_status()
        for item in ET.fromstring(response.content).iter(f"{DAV}response"):
            href = item.findtext(f"{DAV}href") or ""
            etag = item.findtext(f".//{DAV}getetag")
            if (item.findtext(".//{http://owncloud.org/ns}fileid") == str(note_id)
                    and href.startswith(self.files_path) and etag):
                return href, etag if etag.startswith('"') else f'"{etag}"'
        raise Stale("The note file is unavailable; read it before deleting it")

    def _verified(self, note_id: int, content: str) -> dict:
        stored = self.get(note_id)
        if stored["content"] != content:
            raise WriteError("Nextcloud does not hold the note as written")
        return {k: stored[k] for k in ("id", "title", "content", "etag")}

    def create(self, title: str, content: str, category: str = "") -> dict:
        """Creates one note. Notes that existed before are excluded when an unknown outcome is reconciled."""
        before = {n["id"] for n in self.list()}
        created = []

        def landed():
            created[:] = [n["id"] for n in self.list()
                          if n["id"] not in before and (self.find(n["id"]) or {}).get("content") == content]
            return bool(created)
        body = {"title": title, "content": content, "category": category}
        response = send_write(lambda: self.http.post(NOTES, json=body), landed)
        if response is None:
            return self._verified(created[0], content)
        if response.status_code != 200:
            if response.status_code in (400, 401, 403, 404, 405, 409, 413, 415, 422, 429, 507):
                raise WriteRejected(f"Nextcloud refused the note (HTTP {response.status_code})")
            raise WriteError(f"Nextcloud refused the note (HTTP {response.status_code})")
        return self._verified(response.json()["id"], content)

    def update(self, note_id: int, content: str, etag: str | None = None) -> dict:
        """Saves `content` if the note still has the ETag the owner read; Nextcloud makes that check in the write itself."""
        if not etag:
            etag = self.get(note_id)["etag"]
        response = send_write(lambda: self.http.put(f"{NOTES}/{note_id}", json={"content": content},
                                                    headers={"If-Match": f'"{etag}"'}),
                              lambda: (self.find(note_id) or {}).get("content") == content)
        if response is None:
            return self._verified(note_id, content)
        if response.status_code == 404:
            raise MissingRecord(f"no note with id {note_id}")
        if response.status_code == 412:
            raise Stale("the note changed since it was read; read it again")
        if response.status_code != 200:
            raise WriteError(f"Nextcloud refused the note update (HTTP {response.status_code})")
        return self._verified(note_id, content)

    def delete(self, note_id: int, etag: str | None = None) -> dict:
        href, file_etag = self._file(note_id)
        current = self.get(note_id)
        if etag and etag != current["etag"]:
            raise Stale("the note changed since it was read")
        response = send_write(lambda: self.dav.delete(href, headers={"If-Match": file_etag}),
                              lambda: self.http.get(f"{NOTES}/{note_id}").status_code == 404)
        if response is not None and response.status_code == 412:
            raise Stale("the note changed since it was read; read it again")
        if response is not None and response.status_code not in (200, 204, 404):
            raise WriteError(f"Nextcloud refused the note delete (HTTP {response.status_code})")
        if self.http.get(f"{NOTES}/{note_id}").status_code != 404:
            raise WriteError("Nextcloud still holds the note")
        return {k: current[k] for k in ("id", "title")}
