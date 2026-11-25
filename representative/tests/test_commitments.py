"""Approved plans stay busy across retries without conflicting with their own group."""

import asyncio
import copy
import hashlib
import json
from datetime import datetime, timedelta, timezone

import httpx
import icalendar
import pytest

from representative.agent.commitments import AgreedCommitments
from representative.a2a_adapter.worker import CoordinationWorker
from representative.tools.nextcloud import CalendarWriter, Stale, WriteError, describe, single_event
from representative.tools.personal_context import NextcloudContext


START = datetime.fromisoformat("2030-01-11T18:00:00+00:00")
END = START + timedelta(hours=1)
FIELDS = [{"name": "start", "type": "datetime", "role": "window_start"},
          {"name": "end", "type": "datetime", "role": "window_end"}]


def view(group_id="group", version=1, start=START, state="Agreed"):
    terms = {"start": start.isoformat(), "end": (start + timedelta(hours=1)).isoformat()}
    return {"group": {"id": group_id, "title": "Dinner", "state": state, "current_proposal_id": f"{group_id}-v{version}",
                      "proposal_fields": FIELDS},
            "proposals": [{"id": f"{group_id}-v{version}", "version": version, "status": "agreed", "terms": terms,
                           "terms_digest": hashlib.sha256(json.dumps(terms, sort_keys=True, separators=(",", ":")).encode()).hexdigest()}]}


class Calendar(CalendarWriter):
    def __init__(self):
        self.path = "/calendar/"
        self.stored = {}
        self.etag = 0
        self.puts = 0
        self.offline = False
        self.timeout_after_save = False
        self.stale = False

    def objects(self):
        if self.offline:
            raise httpx.ConnectError("offline")
        return [{"href": href, "etag": str(self.etag), "ical": copy.deepcopy(cal)} for href, cal in self.stored.items()]

    def calendar(self):
        cal = icalendar.Calendar()
        for obj in self.objects():
            cal.add_component(obj["ical"].events[0])
        return cal

    def ctag(self):
        return str(self.etag)

    def _get(self, href):
        return self.stored[href].events[0] if href in self.stored else None

    def _put(self, href, cal, precondition):
        self.puts += 1
        if self.stale:
            self.stale = False
            return httpx.Response(412)
        assert precondition == ({"If-Match": str(self.etag)} if href in self.stored else {"If-None-Match": "*"})
        self.stored[href] = copy.deepcopy(cal)
        self.etag += 1
        return None if self.timeout_after_save else httpx.Response(201)


def test_fixed_offset_commitment_retains_its_instant_after_icalendar_round_trip():
    start = datetime.fromisoformat("2026-12-04T19:00:00-08:00")
    end = start + timedelta(hours=1)
    cal = single_event("approved@group", "Dinner", start, end, False)
    stored = icalendar.Calendar.from_ical(cal.to_ical()).events[0]
    assert stored.start == start and stored.end == end
    assert stored.start.utcoffset() is not None


def test_fixed_offsets_survive_icalendar_and_equivalent_instants_allow_conditional_update(tmp_path):
    from representative.tools.nextcloud import single_event
    start = datetime.fromisoformat("2026-12-04T19:00:00-08:00")
    end = start + timedelta(hours=1)
    event = single_event("offset", "Agreed plan", start, end, False)
    restored = icalendar.Calendar.from_ical(event.to_ical()).events[0]
    assert restored.start == start and restored.end == end
    assert restored.start.utcoffset() is not None

    calendar = Calendar()
    sync = AgreedCommitments(tmp_path / "commitments.sqlite", calendar)
    asyncio.run(sync.reconcile([view()]))
    updated = copy.deepcopy(next(iter(calendar.stored.values())))
    prior = describe(updated.events[0])
    for key in ("start", "end"):
        prior[key] = datetime.fromisoformat(prior[key]).astimezone(timezone(timedelta(hours=-8))).isoformat()
    updated.events[0].pop("SUMMARY")
    updated.events[0].add("SUMMARY", "Updated agreed title")
    result = calendar.sync_group(updated, prior)
    assert result["summary"] == "Updated agreed title" and calendar.puts == 2


def test_calendar_titles_follow_the_owner_and_preserve_custom_titles(tmp_path):
    sync = AgreedCommitments(tmp_path / "commitments.sqlite", Calendar(), owner_id="bob")
    group = {"title": "Dinner with Bob", "domain_title": "Dinner", "members": [
        {"owner_id": "alice", "name": "Alice", "role": "organizer"},
        {"owner_id": "bob", "name": "Bob", "role": "participant"},
    ]}
    assert sync.title_for(group) == "Dinner with Alice"
    assert sync.title_for({**group, "title": "Friday celebration"}) == "Friday celebration"


def test_agreed_write_is_idempotent_and_uncertain_success_is_verified(tmp_path):
    calendar = Calendar()
    calendar.timeout_after_save = True
    sync = AgreedCommitments(tmp_path / "commitments.sqlite", calendar)
    asyncio.run(sync.reconcile([view()]))
    asyncio.run(sync.reconcile([view()]))
    assert sync.status("group")["status"] == "synced"
    assert calendar.puts == 1 and len(calendar.stored) == 1
    event = next(iter(calendar.stored.values())).events[0]
    assert describe(event)["group_id"] == "group" and not describe(event)["tentative"]
    assert str(event["TRANSP"]) == "OPAQUE"
    with pytest.raises(WriteError, match="agreed group"):
        calendar.update(str(event["UID"]), {"summary": "changed"})


def test_pending_sync_survives_restart_and_only_fully_agreed_terms_replace_it(tmp_path):
    calendar = Calendar()
    calendar.offline = True
    path = tmp_path / "commitments.sqlite"
    sync = AgreedCommitments(path, calendar)
    asyncio.run(sync.reconcile([view()]))
    assert sync.status("group")["status"] == "pending"
    sync = AgreedCommitments(path, calendar)
    assert sync.readonly().events_between(START, END)
    calendar.offline = False
    asyncio.run(sync.reconcile([view(version=2, start=END, state="AwaitingOwners")]))
    assert sync.status("group")["event"]["start"] == START.isoformat()
    assert sync.status("group")["status"] == "synced"
    asyncio.run(sync.reconcile([view(version=2, start=END)]))
    assert len(calendar.stored) == 1
    assert next(iter(calendar.stored.values())).events[0].start == END
    asyncio.run(sync.reconcile([view()]))  # a late old response cannot undo the later agreement
    assert sync.status("group")["event"]["start"] == END.isoformat()


def test_stale_conditional_write_stays_pending_without_duplicates(tmp_path):
    calendar = Calendar()
    sync = AgreedCommitments(tmp_path / "commitments.sqlite", calendar)
    asyncio.run(sync.reconcile([view()]))
    calendar.stale = True
    asyncio.run(sync.reconcile([view(version=2, start=END)]))
    assert sync.status("group")["status"] == "pending" and len(calendar.stored) == 1
    asyncio.run(sync.reconcile([]))
    assert sync.status("group")["status"] == "synced" and len(calendar.stored) == 1


def test_changed_linked_record_is_not_overwritten(tmp_path):
    calendar = Calendar()
    sync = AgreedCommitments(tmp_path / "commitments.sqlite", calendar)
    asyncio.run(sync.reconcile([view()]))
    event = next(iter(calendar.stored.values())).events[0]
    event["SUMMARY"] = "Owner changed this directly"
    asyncio.run(sync.reconcile([view(version=2, start=END)]))
    assert sync.status("group")["status"] == "pending"
    assert str(next(iter(calendar.stored.values())).events[0]["SUMMARY"]) == "Owner changed this directly"


def test_worker_excludes_own_group_everywhere_but_blocks_other_groups(tmp_path):
    calendar = Calendar()
    sync = AgreedCommitments(tmp_path / "commitments.sqlite", calendar)
    asyncio.run(sync.reconcile([view()]))
    prefs = tmp_path / "preferences.json"
    prefs.write_text(json.dumps({"revision": 1, "preferences": []}))
    source = NextcloudContext({"name": "Alice", "timezone": "UTC"}, calendar, prefs, commitments=sync.readonly())
    request = {"group_id": "group", "proposal_id": "group-v1", "proposal_version": 1,
               "fields": FIELDS, "terms": view()["proposals"][0]["terms"], "group_purpose": "Dinner"}
    worker = CoordinationWorker(source, None)
    assert source.events_between(START, END)[0]["linked_group"]
    assert len(source.events_between(START, END)) == 1
    assert worker._reconcile(request, {"verdict": "acceptable", "reasons": []})["verdict"] == "acceptable"
    get_calendar = next(t for t in worker.tools(request) if t.name == "get_calendar")
    assert get_calendar.run({"start": START.isoformat(), "end": END.isoformat()}) == {"events": []}
    fingerprint = worker.inputs_fingerprint(request)
    asyncio.run(sync.reconcile([view(version=2)]))
    assert worker.inputs_fingerprint(request) == fingerprint
    other = {**request, "group_id": "other"}
    assert worker._reconcile(other, {"verdict": "acceptable", "reasons": []})["verdict"] == "objection"
    assert not hasattr(sync.readonly(), "calendar") and not hasattr(source, "sync_group")


def test_drafts_or_digest_mismatches_never_become_busy(tmp_path):
    sync = AgreedCommitments(tmp_path / "commitments.sqlite", Calendar())
    bad = view()
    bad["proposals"][0]["terms_digest"] = "0" * 64
    asyncio.run(sync.reconcile([view(state="AwaitingOwners"), bad]))
    assert sync.readonly().events_between(START, END) == []


def test_pending_write_survives_restart_and_reopening_preserves_last_agreement(tmp_path):
    calendar = Calendar()
    path = tmp_path / "commitments.sqlite"
    calendar.offline = True
    sync = AgreedCommitments(path, calendar)
    asyncio.run(sync.reconcile([view()]))
    assert sync.status("group")["status"] == "pending"
    assert sync.readonly().events_between(START, END)
    restarted = AgreedCommitments(path, calendar)
    asyncio.run(restarted.reconcile([view(version=2, start=START + timedelta(days=1), state="Evaluating")]))
    assert restarted.status("group")["event"]["proposal_id"] == "group-v1"
    calendar.offline = False
    asyncio.run(restarted.reconcile([]))
    assert restarted.status("group")["status"] == "synced" and len(calendar.stored) == 1


def test_new_agreement_reconciles_an_earlier_write_with_uncertain_outcome(tmp_path):
    class UncertainCalendar(Calendar):
        uncertain = True

        def _verified(self, href, expected):
            if self.uncertain:
                self.uncertain = False
                raise httpx.ReadTimeout("uncertain read after accepted PUT")
            return super()._verified(href, expected)

    calendar = UncertainCalendar()
    path = tmp_path / "commitments.sqlite"
    sync = AgreedCommitments(path, calendar)
    asyncio.run(sync.reconcile([view()]))
    assert sync.status("group")["status"] == "pending" and len(calendar.stored) == 1
    restarted = AgreedCommitments(path, calendar)
    asyncio.run(restarted.reconcile([view(version=2, start=START + timedelta(days=1))]))
    assert restarted.status("group")["status"] == "synced" and len(calendar.stored) == 1
    assert list(calendar.stored.values())[0].events[0].start == START + timedelta(days=1)
