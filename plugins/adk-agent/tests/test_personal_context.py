"""The independent participant stores only fully agreed commitments in its local calendar."""

import asyncio
import hashlib
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import icalendar

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evaluator import OwnerRecords, reconcile
from personal_context import Commitments, PrivateEvidence


def test_plugin_commitments_survive_restart_and_exclude_their_own_group(tmp_path):
    (tmp_path / "profile.json").write_text(json.dumps({"name": "Dave", "timezone": "UTC"}))
    (tmp_path / "preferences.json").write_text(json.dumps({"revision": 1, "preferences": []}))
    (tmp_path / "calendar.ics").write_text("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n")
    start = datetime.fromisoformat("2030-01-11T18:00:00-05:00")
    fields = [{"name": "start", "type": "datetime", "role": "window_start"},
              {"name": "end", "type": "datetime", "role": "window_end"}]
    terms = {"start": start.isoformat(), "end": (start + timedelta(hours=1)).isoformat()}
    digest = hashlib.sha256(json.dumps(terms, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    view = {"group": {"id": "g", "title": "Study", "state": "Agreed", "current_proposal_id": "p",
                      "proposal_fields": fields},
            "proposals": [{"id": "p", "version": 1, "status": "agreed", "terms": terms, "terms_digest": digest}]}
    commitments = Commitments(tmp_path)
    asyncio.run(commitments.reconcile([view]))
    original = (tmp_path / "calendar.ics").read_bytes()
    restarted = Commitments(tmp_path)
    asyncio.run(restarted.reconcile([view]))
    assert (tmp_path / "calendar.ics").read_bytes() == original
    saved_events = icalendar.Calendar.from_ical(original).walk("VEVENT")
    assert len(saved_events) == 1
    assert saved_events[0].start == start
    assert restarted.status("g")["status"] == "synced"
    records = OwnerRecords(tmp_path)
    request = {"group_id": "g", "proposal_id": "p", "proposal_version": 1, "fields": fields, "terms": terms}
    assert reconcile(records, request, {"verdict": "acceptable", "reasons": []})["verdict"] == "acceptable"
    other = {**request, "group_id": "another"}
    assert reconcile(records, other, {"verdict": "acceptable", "reasons": []})["verdict"] == "objection"
    evidence = PrivateEvidence(tmp_path)
    evidence.save(records, other, reconcile(records, other, {"verdict": "acceptable", "reasons": []}))
    assert evidence.get("another", "p")["sources"][0]["title"] == "Study"
    assert evidence.get("g") is None
    view["group"]["state"] = "Evaluating"
    view["proposals"][0]["terms"] = {**terms, "start": (start + timedelta(days=1)).isoformat()}
    asyncio.run(restarted.reconcile([view]))
    assert (tmp_path / "calendar.ics").read_bytes() == original
