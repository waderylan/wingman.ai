"""Weekly repeating events go through the same owner write path as single events: created, read back as
occurrences, edited or deleted as a whole series at the ETag the owner saw. No server runs."""

import copy
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import icalendar
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from representative.agent.owner_writes import OwnerWrites
from representative.tools.calendar import repeat_rule
from representative.tools.nextcloud import CalendarWriter, WriteError

LA = ZoneInfo("America/Los_Angeles")
MONDAY = datetime(2030, 1, 7, 19, tzinfo=LA)
WINDOW = (datetime(2030, 1, 7, tzinfo=LA), datetime(2030, 1, 21, tzinfo=LA))


class Http:
    def __init__(self, store):
        self.store = store

    def delete(self, href, headers):
        if headers["If-Match"] != self.store.etags[href]:
            return httpx.Response(412)
        del self.store.stored[href]
        return httpx.Response(204)


class Calendar(CalendarWriter):
    """Nextcloud's conditional PUT and DELETE over an in-memory store with one ETag per object."""

    def __init__(self):
        self.path = "/calendar/"
        self.stored, self.etags, self.puts = {}, {}, 0
        self.http = Http(self)

    def objects(self):
        return [{"href": h, "etag": self.etags[h], "ical": copy.deepcopy(c)} for h, c in self.stored.items()]

    def _get(self, href):
        return self.stored[href].events[0] if href in self.stored else None

    def _put(self, href, cal, precondition):
        self.puts += 1
        if precondition.get("If-Match", self.etags.get(href)) != self.etags.get(href):
            return httpx.Response(412)
        self.stored[href] = copy.deepcopy(cal)
        self.etags[href] = f'"{self.puts}"'
        return httpx.Response(201)

    def starts(self):
        return [e["start"][:16] for e in self.events(*WINDOW, LA)]


class Notifier:
    async def context_changed(self):
        return []


@pytest.fixture
def writes(tmp_path):
    return OwnerWrites(Calendar(), None, tmp_path / "preferences.json", {}, Notifier(), InMemorySaver())


def created(writes, repeat):
    result = writes.create_event("yoga@representative", "Yoga", MONDAY, MONDAY.replace(hour=20), repeat=repeat)
    assert result["saved"], result
    return result["record"]["uid"]


def series_etag(writes):
    return writes.calendar.events(*WINDOW, LA)[0]["etag"]


def test_a_weekly_series_reads_back_as_occurrences_on_its_days_up_to_its_last_date(writes):
    created(writes, repeat_rule(["TH", "TU"], "2030-01-15"))
    assert writes.calendar.starts() == ["2030-01-08T19:00", "2030-01-10T19:00", "2030-01-15T19:00"]
    first = writes.calendar.events(*WINDOW, LA)[0]
    assert first["repeats"] and first["repeat"] == {"days": ["TU", "TH"], "until": "2030-01-15"}
    assert all(e["tentative"] is False for e in writes.calendar.events(*WINDOW, LA))


def test_editing_a_series_changes_every_occurrence_at_the_etag_the_owner_saw(writes):
    uid = created(writes, repeat_rule(["TU", "TH"]))
    etag = series_etag(writes)
    thursday = datetime(2030, 1, 10, 18, 30, tzinfo=LA)
    changes = {"summary": "Run", "start": thursday, "end": thursday.replace(hour=19, minute=30),
               "repeat": repeat_rule(["MO", "WE", "FR"], "2030-01-16"), "tentative": True}
    result = writes.update_event(uid, changes, etag)
    assert result["saved"], result
    assert writes.calendar.starts() == ["2030-01-09T18:30", "2030-01-11T18:30", "2030-01-14T18:30", "2030-01-16T18:30"]
    assert {e["summary"] for e in writes.calendar.events(*WINDOW, LA)} == {"Run"}
    assert writes.calendar.events(*WINDOW, LA)[0]["tentative"] is True
    assert len(writes.calendar.objects()) == 1


def test_a_stale_etag_refuses_the_series_edit_and_delete(writes):
    uid = created(writes, repeat_rule(["TU"]))
    old = series_etag(writes)
    assert writes.update_event(uid, {"summary": "Pilates"}, old)["saved"]
    for result in (writes.update_event(uid, {"summary": "Barre"}, old), writes.delete_event(uid, old)):
        assert result["stale"] and not result["saved"]
    assert {e["summary"] for e in writes.calendar.events(*WINDOW, LA)} == {"Pilates"}


def test_deleting_a_series_removes_every_occurrence(writes):
    uid = created(writes, repeat_rule(["TU", "TH"]))
    assert writes.delete_event(uid, series_etag(writes))["saved"]
    assert writes.calendar.starts() == []


def test_a_series_with_a_changed_occurrence_is_refused_for_edits_but_can_be_deleted(writes):
    uid = created(writes, repeat_rule(["TU"]))
    href = next(iter(writes.calendar.stored))
    override = copy.deepcopy(writes.calendar.stored[href].events[0])
    override.add("recurrence-id", datetime(2030, 1, 8, 19, tzinfo=LA))
    writes.calendar.stored[href].add_component(override)
    result = writes.update_event(uid, {"summary": "Pilates"}, series_etag(writes))
    assert not result["saved"] and "can't be edited" in result["error"]
    assert writes.delete_event(uid, series_etag(writes))["saved"]


def test_a_retried_series_edit_after_an_unrecorded_save_does_not_write_twice(writes, monkeypatch):
    uid = created(writes, repeat_rule(["TU"]))
    etag = series_etag(writes)
    tuesday = datetime(2030, 1, 15, 8, tzinfo=LA)
    changes = {"start": tuesday, "end": tuesday.replace(hour=9)}
    complete = writes.operations.complete_operation
    monkeypatch.setattr(writes.operations, "complete_operation", lambda *a: (_ for _ in ()).throw(RuntimeError("crash")))
    with pytest.raises(RuntimeError):
        writes.update_event(uid, changes, etag, "op-1")
    monkeypatch.setattr(writes.operations, "complete_operation", complete)
    puts = writes.calendar.puts
    assert writes.update_event(uid, changes, etag, "op-1")["saved"]
    assert writes.calendar.puts == puts and writes.calendar.starts()[0] == "2030-01-08T08:00"
