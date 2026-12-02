"""Private citations survive restart and never enter the disclosure projection."""

import asyncio
import json

from representative.a2a_adapter.worker import CoordinationWorker
from schemas.notes import compile_note_check, note_passages
from representative.disclosure.gate import release
from representative.tests.test_worker import ScriptedModel, dinner_request, note_source


def test_note_citation_is_private_durable_and_identifies_changed_context(tmp_path):
    source = note_source(tmp_path)
    request = dinner_request()
    path = tmp_path / "evidence.sqlite"
    passage = source.notes()[0]["content"]
    model = ScriptedModel([[("submit_note_check", {"status": "conflict", "firmness": "firm", "owner_question": "",
            "comparison": "Known venue conflicts with the owner's direct preference",
            "passage_ids": [note_passages(source.notes()[0])[0][0]["id"]], "field": "option"})]])
    draft = asyncio.run(CoordinationWorker(source, model, path).evaluate(request))
    restarted = CoordinationWorker(source, None, path)
    evidence = restarted.private_evaluation(request["group_id"], request["proposal_id"])
    assert evidence["sources"] == [{"kind": "note", "id": "food", "title": "food", "field": "option",
                                    "quote": passage, "description": passage, "href": "/notes/food"}]
    assert evidence["context_changed"] is False
    assert evidence["input_check_available"] is True and evidence["current_input_changes"] == []
    assert restarted.private_evaluation("another-group") is None
    assert restarted.private_evaluation(request["group_id"], "wrong-proposal") is None
    assert "request" not in evidence and "fingerprint" not in evidence
    (tmp_path / "notes" / "food.md").write_text("I like all food now.")
    changed = restarted.private_evaluation(request["group_id"], request["proposal_id"])
    assert changed["context_changed"] is True
    assert changed["sources"][0]["quote"] == passage  # evaluated source, never replaced with invented current evidence
    assert changed["current_input_changes"][0]["kind"] == "note"
    assert changed["current_input_changes"][0]["title"] == "food"
    assert changed["current_input_changes"][0]["change"] == "changed"
    shared = release(request, draft, {"revision": 1, "operations": ["verdict", "reason_categories"]},
                     source.context_revision())
    assert passage not in json.dumps(shared)
    assert "sources" not in shared and "note_evidence" not in shared
    assert "input_references" not in shared and "current_input_changes" not in shared


def test_removed_conflict_has_before_after_evidence_without_other_group_sources(tmp_path):
    source = note_source(tmp_path)
    request = dinner_request()
    path = tmp_path / "evidence.sqlite"
    worker = CoordinationWorker(source, None, path)
    citations = [{"note_id": "food", "passage_id": note_passages(source.notes()[0])[0][0]["id"], "field": "option", "quote": source.notes()[0]["content"]}]
    checked = compile_note_check(source.notes()[0], request, {"status": "conflict", "firmness": "firm",
        "comparison": "The chosen food conflicts with the stated dislike", "passage_ids": [citations[0]["passage_id"]],
        "field": "option", "owner_question": ""})
    worker._reconcile(request, {"verdict": "acceptable", "reasons": [], "_note_checks": [checked]})
    other = {**request, "group_id": "other", "proposal_id": "other-v1"}
    worker._reconcile(other, {"verdict": "acceptable", "reasons": []})
    worker._reconcile(request, {"verdict": "acceptable", "reasons": []})
    evidence = worker.private_evaluation(request["group_id"])
    assert evidence["sources"] == []
    assert evidence["changes"][0]["before"]["id"] == "food" and evidence["changes"][0]["after"] is None
    assert worker.private_evaluation("other")["changes"] == []


def test_source_change_after_evaluation_fails_a2a_without_releasing_stale_evidence(tmp_path):
    from representative.a2a_adapter.server import CoordinationExecutor
    from representative.disclosure.probing import RequestLedger

    source = note_source(tmp_path)
    request = {**dinner_request(), "correlation_id": "m1"}
    grants = tmp_path / "grants.json"
    grants.write_text(json.dumps({request["group_id"]: {"revision": 1, "domain": "plan",
                                                     "operations": ["verdict", "reason_categories"]}}))

    class ChangedWorker(CoordinationWorker):
        async def evaluate(self, request):
            draft = await super().evaluate(request)
            (tmp_path / "notes" / "food.md").write_text("I now have another food preference.")
            return draft

    class Updater:
        failed_text = None
        artifacts = []

        async def start_work(self):
            pass

        async def failed(self, message):
            self.failed_text = message.parts[0].text

        async def add_artifact(self, *args, **kwargs):
            self.artifacts.append(args)

    worker = ChangedWorker(source, ScriptedModel([]),
                           tmp_path / "evidence.sqlite")
    ledger = RequestLedger(tmp_path / "requests.sqlite")
    updater = Updater()
    asyncio.run(CoordinationExecutor(worker, grants, ledger)._answer(request, updater))
    assert updater.failed_text == "personal context changed during evaluation; retry later"
    assert updater.artifacts == [] and ledger.last_evaluation(request["group_id"]) is None
    snapshot = worker.private_evaluation(request["group_id"])
    assert snapshot["status"] == "stale" and snapshot["context_changed"] is True


class MutableContext:
    def __init__(self):
        self.rules = [{"id": "budget", "kind": "hard", "source": "explicit", "text": "Dinner below thirty",
                       "field": "cost_per_person_usd", "op": "<=", "value": 30}]
        self.documents = [{"id": "food", "title": "Food preferences", "content": "PRIVATE UNCITED NOTE CONTENT"}]
        self.events = []
        self.reads = {"rules": 0, "notes": 0, "events": 0}
        self.offline = False

    def preferences(self):
        self.reads["rules"] += 1
        return self.rules

    def notes(self):
        self.reads["notes"] += 1
        return self.documents

    def events_between(self, start, end):
        self.reads["events"] += 1
        if self.offline:
            raise RuntimeError("private network failure details")
        return self.events


def test_current_inputs_identify_changed_records_before_recheck_without_claiming_causes(tmp_path):
    source = MutableContext()
    worker = CoordinationWorker(source, None, tmp_path / "evidence.sqlite")
    request = dinner_request()
    checks = [compile_note_check(note, request, {"status": "out_of_scope",
              "comparison": "The note contains no relevant requirement", "passage_ids": [], "field": "", "owner_question": ""})
              for note in source.notes()]
    draft = worker._reconcile(request, {"verdict": "acceptable", "reasons": [], "_note_checks": checks})
    source.rules[0] = {**source.rules[0], "value": 10}
    source.documents = [{"id": "new", "title": "New food note", "content": "ANOTHER PRIVATE NOTE"}]
    source.events = [{"uid": "flight", "summary": "Flight home", "start": request["terms"]["start"],
                      "end": request["terms"]["end"], "tentative": False}]
    source.reads = {"rules": 0, "notes": 0, "events": 0}
    snapshot = worker.private_evaluation(request["group_id"], request["proposal_id"])
    assert source.reads == {"rules": 1, "notes": 1, "events": 1}
    assert snapshot["context_changed"] and snapshot["input_check_available"]
    assert snapshot["verdict"] == "acceptable" and snapshot["sources"] == []
    changes = {(c["kind"], c["id"]): c for c in snapshot["current_input_changes"]}
    assert changes[("rule", "budget")]["change"] == "changed"
    assert changes[("note", "food")]["change"] == "removed"
    assert changes[("note", "food")]["title"] == "Food preferences"
    assert changes[("note", "new")]["change"] == "added"
    calendar_change = next(c for c in changes.values() if c["kind"] == "calendar")
    assert calendar_change["title"] == "Flight home" and calendar_change["change"] == "added"
    assert "%2B00%3A00" in calendar_change["href"]  # an aware instant, never a UTC-coerced date-only link
    stored = worker.evidence.get(request["group_id"], request["proposal_id"])
    assert set(stored["input_references"][0]) == {"kind", "id", "title", "hash", "href"}
    assert "input_references" not in snapshot
    assert all("hash" not in (c[side] or {}) for c in changes.values() for side in ("before", "after"))
    assert "PRIVATE UNCITED NOTE CONTENT" not in json.dumps(snapshot)
    assert "ANOTHER PRIVATE NOTE" not in json.dumps(snapshot)
    assert worker.private_evaluation("other-owner-group") is None
    shared = release(request, draft, {"revision": 1, "operations": ["verdict", "reason_categories"]}, "0" * 16)
    assert "Flight home" not in json.dumps(shared) and "input_references" not in shared


def test_current_input_failure_does_not_invent_changed_sources(tmp_path):
    source = MutableContext()
    worker = CoordinationWorker(source, None, tmp_path / "evidence.sqlite")
    request = dinner_request()
    worker._reconcile(request, {"verdict": "acceptable", "reasons": []})
    source.offline = True
    snapshot = worker.private_evaluation(request["group_id"])
    assert snapshot["context_changed"] is True and snapshot["input_check_available"] is False
    assert snapshot["current_input_changes"] == []
    assert "private network failure details" not in json.dumps(snapshot)
