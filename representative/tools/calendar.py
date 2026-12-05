"""Recurrence expansion shared by every calendar source."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import icalendar
import recurring_ical_events


def events_between(calendar: icalendar.Calendar, start: datetime, end: datetime, zone: ZoneInfo,
                   shift: timedelta = timedelta(0)) -> list[dict]:
    """Events overlapping [start, end), moved by `shift`, that can block time. Events marked free are left out;
    a tentative event and an all-day event not marked busy are reported as `tentative`, the rest are busy.

    Floating and all-day times are read in `zone`, the owner's timezone.
    """
    margin = timedelta(days=1)
    occurrences = recurring_ical_events.of(calendar).between(start - shift - margin, end - shift + margin)
    events = []
    for event in occurrences:
        if str(event.get("STATUS", "")).upper() == "CANCELLED" or is_free(event):
            continue
        ev_start = as_datetime(event.start, zone) + shift
        ev_end = as_datetime(event.end, zone) + shift
        if ev_start < end and ev_end > start:
            events.append({
                "uid": str(event.get("UID", "")),
                "summary": str(event.get("SUMMARY", "")),
                "start": ev_start.isoformat(),
                "end": ev_end.isoformat(),
                "tentative": is_tentative(event) or is_unmarked_all_day(event),
                **group_metadata(event),
            })
    return sorted(events, key=lambda e: e["start"])


WEEKDAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]


def repeat_rule(days, until=None) -> dict:
    """A weekly repeat: the weekdays it falls on and an optional last date (YYYY-MM-DD)."""
    days = list(days)
    if not days or not set(days) <= set(WEEKDAYS):
        raise ValueError(f"days must be a non-empty list of {', '.join(WEEKDAYS)}")
    if until:
        try:
            until = date.fromisoformat(str(until)).isoformat()
        except ValueError:
            raise ValueError("until must be a date like 2030-03-01")
    return {"days": [d for d in WEEKDAYS if d in days], "until": until or None}


def repeat_of(event) -> dict | None:
    """The repeat rule when the event repeats weekly in the shape `repeat_rule` makes, else None."""
    rule = event.get("RRULE")
    if not isinstance(rule, dict) or set(rule) - {"FREQ", "BYDAY", "UNTIL"} or rule.get("FREQ") != ["WEEKLY"]:
        return None
    until = rule["UNTIL"][0] if "UNTIL" in rule else None
    if isinstance(until, datetime):
        zone = getattr(event.start, "tzinfo", None)
        until = (until.astimezone(zone) if zone and until.tzinfo else until).date()
    try:
        return repeat_rule([str(d) for d in rule.get("BYDAY", [])] or [WEEKDAYS[event.start.weekday()]], until)
    except ValueError:
        return None


def group_metadata(event) -> dict:
    """Only application-owned calendar events carry a link to an agreed group."""
    group_id = str(event.get("X-CAPSTONE-GROUP-ID", ""))
    if not group_id:
        return {}
    return {"group_id": group_id, "proposal_id": str(event.get("X-CAPSTONE-PROPOSAL-ID", "")),
            "terms_digest": str(event.get("X-CAPSTONE-TERMS-DIGEST", "")), "linked_group": True}


def group_uid(group_id: str) -> str:
    import hashlib
    return f"group-{hashlib.sha256(group_id.encode()).hexdigest()}@capstone.local"


def is_tentative(event) -> bool:
    """Only the explicit calendar status makes an event tentative."""
    return str(event.get("STATUS", "")).upper() == "TENTATIVE"


def is_free(event) -> bool:
    """An event marked free (TRANSP:TRANSPARENT) that is not tentative never blocks time."""
    return str(event.get("TRANSP", "")).upper() == "TRANSPARENT" and not is_tentative(event)


def is_unmarked_all_day(event) -> bool:
    """A reminder, birthday or holiday: an all-day event the owner has not marked busy (TRANSP:OPAQUE)."""
    return not isinstance(event.start, datetime) and str(event.get("TRANSP", "")).upper() != "OPAQUE"


def as_datetime(value, zone: ZoneInfo) -> datetime:
    """Interpret dates and floating clocks in the owner's zone; retain aware instants."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=zone)
    if isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=zone)
    raise ValueError(f"unsupported calendar time {value!r}")
