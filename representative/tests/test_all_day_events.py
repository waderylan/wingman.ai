"""Calendar display and busy-time checks interpret DATE events in the same owner zone."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import icalendar
import pytest

from representative.tools.calendar import events_between
from representative.tools.nextcloud import CalendarWriter


@pytest.mark.parametrize("zone_name", ["America/Los_Angeles", "Pacific/Auckland"])
def test_all_day_occurrences_keep_local_midnights_and_exclusive_end(zone_name):
    zone = ZoneInfo(zone_name)
    start = datetime(2030, 3, 9, tzinfo=zone)
    end = datetime(2030, 3, 12, tzinfo=zone)
    event = icalendar.Event()
    event.add("uid", "holiday")
    event.add("summary", "Simulated holiday")
    event.add("dtstart", date(2030, 3, 9))
    event.add("dtend", date(2030, 3, 11))
    calendar = icalendar.Calendar()
    calendar.add_component(event)
    writer = CalendarWriter.__new__(CalendarWriter)
    writer.objects = lambda: [{"ical": calendar, "etag": "holiday-revision"}]

    displayed = writer.events(start, end, zone)
    busy = events_between(calendar, start, end, zone)
    assert len(displayed) == len(busy) == 1
    assert displayed[0]["start"] == busy[0]["start"] == start.isoformat()
    assert displayed[0]["end"] == busy[0]["end"] == datetime(2030, 3, 11, tzinfo=zone).isoformat()
    assert displayed[0]["etag"] == "holiday-revision"
    boundary = datetime(2030, 3, 11, tzinfo=zone)
    assert writer.events(boundary, boundary + timedelta(hours=1), zone) == []
