"""Private calendar evidence retains authoritative freshness without repeated downloads."""

import copy
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import icalendar
import pytest

from representative.tools.personal_context import NextcloudContext


class Calendar:
    def __init__(self):
        self.tag = "1"
        self.reads = 0
        self.tags = 0
        self.summary = "Original"
        self.change_during_read = False

    def ctag(self):
        self.tags += 1
        return self.tag

    def calendar(self):
        self.reads += 1
        result = icalendar.Calendar()
        event = icalendar.Event()
        event.add("uid", "one")
        event.add("summary", self.summary)
        event.add("dtstart", datetime(2030, 1, 7, 12, tzinfo=timezone.utc))
        event.add("dtend", datetime(2030, 1, 7, 13, tzinfo=timezone.utc))
        result.add_component(event)
        if self.change_during_read:
            self.tag = "changed"
        return result


def context(tmp_path, reader):
    path = tmp_path / "preferences.json"
    path.write_text(json.dumps({"revision": 1, "preferences": []}))
    return NextcloudContext({"timezone": "UTC"}, reader, path)


START = datetime(2030, 1, 7, tzinfo=timezone.utc)
END = START + timedelta(days=1)


def test_unchanged_calendar_reuses_one_download_and_one_expansion(tmp_path, monkeypatch):
    from representative.tools import calendar as calendar_logic
    reader = Calendar()
    source = context(tmp_path, reader)
    original = calendar_logic.events_between
    expansions = []

    def expand(*args):
        expansions.append(1)
        return original(*args)

    monkeypatch.setattr(calendar_logic, "events_between", expand)
    first = source.events_between(START, END)
    first[0]["summary"] = "Caller mutation"
    for _ in range(3):
        assert source.events_between(START, END)[0]["summary"] == "Original"
    assert reader.reads == 1 and len(expansions) == 1 and reader.tags == 5
    reader.summary, reader.tag = "Changed", "2"
    assert source.events_between(START, END)[0]["summary"] == "Changed"
    assert reader.reads == 2 and len(expansions) == 2


def test_concurrent_polls_coalesce_full_calendar_reads(tmp_path):
    reader = Calendar()
    source = context(tmp_path, reader)
    with ThreadPoolExecutor(max_workers=8) as workers:
        results = list(workers.map(lambda _: source.events_between(START, END), range(12)))
    assert all(result == results[0] for result in results) and reader.reads == 1


def test_changed_or_unavailable_revision_cannot_reuse_saved_calendar(tmp_path):
    reader = Calendar()
    source = context(tmp_path, reader)
    source.events_between(START, END)
    reader.tag = ""
    source.events_between(START, END)
    source.events_between(START, END)
    assert reader.reads == 3
    reader.tag, reader.change_during_read = "3", True
    with pytest.raises(RuntimeError, match="calendar changed"):
        source.events_between(START, END)
    reader.change_during_read, reader.summary = False, "Fresh"
    assert source.events_between(START, END)[0]["summary"] == "Fresh"


def test_new_agreements_are_merged_even_when_calendar_revision_does_not_change(tmp_path):
    reader = Calendar()
    source = context(tmp_path, reader)
    saved = []

    class Commitments:
        def events_between(self, start, end):
            return copy.deepcopy(saved)

        def group_ids(self):
            return {item["group_id"] for item in saved}

    source.set_commitments(Commitments())
    assert len(source.events_between(START, END)) == 1
    saved.append({"uid": "agreement", "group_id": "g", "start": START.isoformat(), "end": END.isoformat()})
    assert len(source.events_between(START, END)) == 2 and reader.reads == 1
