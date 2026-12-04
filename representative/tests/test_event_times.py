"""Events stored in UTC or another fixed offset read back in the owner's zone, so "same time" stays the same time."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import icalendar
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from representative.agent.owner_inputs import owner_time
from representative.agent.owner_writes import OwnerWrites
from representative.tests.test_repeating_events import Calendar, Notifier
from representative.tools.nextcloud import wrap

LA = ZoneInfo("America/Los_Angeles")
WINDOW = (datetime(2030, 12, 1, tzinfo=LA), datetime(2030, 12, 15, tzinfo=LA))
NINE_AM = datetime(2030, 12, 3, 9, tzinfo=LA)


def stored(writes, start: datetime) -> str:
    """An event saved by another client with `start` exactly as given (UTC or a fixed offset)."""
    event = icalendar.Event()
    event.add("uid", "allergy@elsewhere")
    event.add("summary", "Allergy shot")
    event.add("dtstart", start)
    event.add("dtend", start + timedelta(minutes=30))
    href = "/calendar/allergy.ics"
    writes.calendar.stored[href] = wrap(event)
    writes.calendar.etags[href] = '"seed"'
    return "allergy@elsewhere"


@pytest.mark.parametrize("start", [NINE_AM.astimezone(timezone.utc),
                                   NINE_AM.astimezone(timezone(timedelta(hours=-5)))])
def test_same_time_reschedule_keeps_the_owners_local_time(tmp_path, start):
    writes = OwnerWrites(Calendar(), None, tmp_path / "preferences.json", {}, Notifier(), InMemorySaver())
    uid = stored(writes, start)
    [event] = writes.calendar.events(*WINDOW, LA)
    # "Same time" on another day: the wall-clock time the owner sees, passed back as a tool argument.
    moved = {k: owner_time(f"2030-12-10T{event[k][11:19]}", LA) for k in ("start", "end")}
    result = writes.update_event(uid, moved, event["etag"], operation_id="reschedule")
    assert result["saved"], result
    assert datetime.fromisoformat(writes.calendar.get(uid)["start"]) == datetime(2030, 12, 10, 9, tzinfo=LA)


def test_a_restarted_series_retime_recognises_its_saved_utc_result(tmp_path, monkeypatch):
    writes = OwnerWrites(Calendar(), None, tmp_path / "preferences.json", {}, Notifier(), InMemorySaver())
    uid = stored(writes, NINE_AM.astimezone(timezone.utc))
    writes.calendar.stored["/calendar/allergy.ics"].events[0].add("rrule", {"FREQ": ["WEEKLY"], "BYDAY": ["TU"]})
    etag = writes.calendar.events(*WINDOW, LA)[0]["etag"]
    changes = {"start": datetime(2030, 12, 10, 10, tzinfo=LA), "end": datetime(2030, 12, 10, 10, 30, tzinfo=LA)}
    complete = writes.operations.complete_operation

    def stop(*args):
        raise RuntimeError("stopped before recording the result")

    monkeypatch.setattr(writes.operations, "complete_operation", stop)
    with pytest.raises(RuntimeError):
        writes.update_event(uid, changes, etag, operation_id="retime")
    monkeypatch.setattr(writes.operations, "complete_operation", complete)
    assert writes.update_event(uid, changes, etag, operation_id="retime")["saved"]
