"""Operational model failures remain retryable work, distinct from semantic uncertainty."""

import asyncio
import json
import sqlite3

import pytest
from a2a.helpers import get_data_parts
from a2a.types import TaskState

from representative.a2a_adapter.server import build_a2a_app
from representative.a2a_adapter.worker import CoordinationWorker
from representative.disclosure.probing import RequestLedger
from representative.models.client import Completion, ModelError, ToolCall
from representative.tests.test_probing import send
from representative.tests.test_worker import dinner_request, note_source
from schemas.notes import note_passages


class FailureModel:
    def __init__(self, phase, failure):
        self.phase, self.failure = phase, failure

    async def complete(self, messages, tools):
        note = tools[0]["function"]["name"] == "submit_note_check"
        assert "check_requirements" not in {t["function"]["name"] for t in tools}
        calls = []
        if (self.phase == "note") != note:
            calls = [ToolCall("finish", "submit_evaluation", {"verdict": "acceptable", "reasons": [],
                "spending_assessment": {"scope": "spending_required", "complete_total": True, "reason": "The fixture supplies a complete total."}})]
        elif self.failure == "provider":
            raise ModelError("PRIVATE-FAILURE-CANARY", retryable=True)
        elif self.failure == "semantic":
            calls = [ToolCall("note", "submit_note_check", {"comparison": "A relevant external fact is unavailable.",
                "passage_ids": [], "field": "", "owner_question": "", "status": "missing_information"})]
        return Completion(content="", tool_calls=calls, finish_reason="tool_calls", provider="test", model="test",
                          usage={}, seconds=0)


@pytest.mark.parametrize("phase,failure", [("note", "provider"), ("note", "invalid_result"),
                                          ("primary", "provider"), ("primary", "invalid_result")])
def test_failed_model_work_releases_no_semantic_answer_or_owner_question(tmp_path, phase, failure):
    source = note_source(tmp_path)
    if phase == "primary":
        source.notes = lambda: []
        source.preferences = lambda: [{"id": "fee-preference", "kind": "soft", "source": "explicit",
            "text": "Prefer under $50", "field": "cost_per_person_usd", "op": "<=", "value": 50}]
    evidence_path = tmp_path / "private.sqlite"
    worker = CoordinationWorker(source, FailureModel(phase, failure), evidence_path)
    grant_path = tmp_path / "grants.json"
    grant_path.write_text(json.dumps({"g1": {"revision": 1, "domain": "plan", "operations": ["verdict"]}}))
    ledger = RequestLedger(tmp_path / "requests.sqlite")
    app = build_a2a_app("Bob", "http://rep.test", worker, grant_path, ledger, "token")
    request = {**dinner_request(), "schema_version": "1", "correlation_id": "m1"}
    task = asyncio.run(send(app, request))
    assert task.status.state == TaskState.TASK_STATE_FAILED and not task.artifacts
    assert task.status.message.parts[0].text == "request failed; retry later"
    assert worker.evidence.questions() == [] and worker.evidence.get("g1") is None
    assert ledger.last_evaluation("g1") is None
    with sqlite3.connect(evidence_path) as db:
        errors = db.execute("SELECT saved FROM model_traces WHERE kind LIKE '%:failure'").fetchall()
        assert len(errors) == 1 and "PRIVATE-FAILURE-CANARY" not in errors[0][0]
        assert json.loads(json.loads(errors[0][0])[0]["content"])["retryable"] is True
        assert db.execute("SELECT COUNT(*) FROM note_checks").fetchone()[0] == 0


def test_a_completed_missing_information_judgment_is_semantic_uncertainty(tmp_path):
    source = note_source(tmp_path)
    worker = CoordinationWorker(source, FailureModel("note", "semantic"), tmp_path / "private.sqlite")
    grant_path = tmp_path / "grants.json"
    grant_path.write_text(json.dumps({"g1": {"revision": 1, "domain": "plan", "operations": ["verdict"]}}))
    ledger = RequestLedger(tmp_path / "requests.sqlite")
    app = build_a2a_app("Bob", "http://rep.test", worker, grant_path, ledger, "token")
    task = asyncio.run(send(app, {**dinner_request(), "schema_version": "1", "correlation_id": "m1"}))
    assert task.status.state == TaskState.TASK_STATE_COMPLETED
    assert get_data_parts(task.artifacts[0].parts)[0]["verdict"] == "unknown"
    assert worker.evidence.questions() == [] and ledger.last_evaluation("g1") is not None


@pytest.mark.parametrize("condition,expected", [("empty", "acceptable"), ("busy", "objection"),
                                              ("hard_cost", "objection"), ("unknown_cost", "unknown")])
def test_empty_rules_require_spending_assessment_only_when_acceptance_is_possible(tmp_path, condition, expected):
    source, request = note_source(tmp_path), dinner_request()
    source.notes = lambda: []
    if condition == "busy":
        source.events_between = lambda *args: [{"summary": "Private event", "start": request["terms"]["start"],
                                               "end": request["terms"]["end"], "tentative": False}]
    elif condition == "hard_cost":
        (tmp_path / "preferences.json").write_text(json.dumps([{"id": "cap", "kind": "hard", "source": "explicit",
            "text": "Never over $5", "field": "cost_per_person_usd", "op": "<=", "value": 5}]))
    elif condition == "unknown_cost":
        request["terms"]["cost_per_person_usd"] = None
    class SpendingModel:
        calls = 0
        async def complete(self, messages, tools):
            assert condition == "empty"
            self.calls += 1
            return Completion(content="", finish_reason="tool_calls", provider="test", model="test", usage={}, seconds=0,
                tool_calls=[ToolCall("finish", "submit_evaluation", {"verdict": "acceptable", "reasons": [],
                    "spending_assessment": {"scope": "spending_required", "complete_total": True,
                                            "reason": "The fixture supplies the complete required total."}})])
    model = SpendingModel()
    assert asyncio.run(CoordinationWorker(source, model).evaluate(request))["verdict"] == expected
    assert model.calls == (1 if condition == "empty" else 0)


def test_empty_rules_still_run_the_mandatory_private_note_check(tmp_path):
    source = note_source(tmp_path)
    class NoteOnly:
        calls = 0
        async def complete(self, messages, tools):
            self.calls += 1
            if [t["function"]["name"] for t in tools] != ["submit_note_check"]:
                return Completion(content="", finish_reason="tool_calls", provider="test", model="test", usage={}, seconds=0,
                    tool_calls=[ToolCall("finish", "submit_evaluation", {"verdict": "acceptable", "reasons": [],
                        "spending_assessment": {"scope": "spending_required", "complete_total": True,
                                                "reason": "The fixture supplies the complete required total."}})])
            return Completion(content="", finish_reason="tool_calls", provider="test", model="test", usage={}, seconds=0,
                tool_calls=[ToolCall("note", "submit_note_check", {"comparison": "The proposed meal chooses the explicitly disliked cuisine.",
                    "passage_ids": [note_passages(source.notes()[0])[0][0]["id"]], "field": "option", "owner_question": "", "status": "conflict"})])
    model = NoteOnly()
    result = asyncio.run(CoordinationWorker(source, model).evaluate(dinner_request()))
    assert model.calls == 2 and result["verdict"] == "objection"
    assert {"category": "hard_requirement", "field": "option"} in result["reasons"]
