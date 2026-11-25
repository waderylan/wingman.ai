"""Recurrence expansion shared by every calendar source."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import icalendar
import recurring_ical_events


def events_between(calendar: icalendar.Calendar, start: datetime, end: datetime, zone: ZoneInfo,
                   shift: timedelta = timedelta(0)) -> list[dict]:
    """Events overlapping [start, end), moved by `shift`. Every event is busy unless it is tentative.

    Floating and all-day times are read in `zone`, the owner's timezone.
    """
    margin = timedelta(days=1)
    occurrences = recurring_ical_events.of(calendar).between(start - shift - margin, end - shift + margin)
    events = []
    for event in occurrences:
        if str(event.get("STATUS", "")).upper() == "CANCELLED":
            continue
        ev_start = _as_datetime(event.start, zone) + shift
        ev_end = _as_datetime(event.end, zone) + shift
        if ev_start < end and ev_end > start:
            events.append({
                "uid": str(event.get("UID", "")),
                "summary": str(event.get("SUMMARY", "")),
                "start": ev_start.isoformat(),
                "end": ev_end.isoformat(),
                "tentative": is_tentative(event),
                **group_metadata(event),
            })
    return sorted(events, key=lambda e: e["start"])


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


def _as_datetime(value, zone: ZoneInfo) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=zone)
    if isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=zone)
    raise ValueError(f"unsupported calendar time {value!r}")
