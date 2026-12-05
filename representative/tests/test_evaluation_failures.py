"""Operational model failures remain retryable work, distinct from semantic uncertainty."""

import asyncio
import json
import sqlite3
from collections import Counter

import pytest
from a2a.helpers import get_data_parts
from a2a.types import TaskState

from representative.a2a_adapter.server import build_a2a_app
from representative.a2a_adapter.worker import NOTE_CHECKS_AT_ONCE, CoordinationWorker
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
    app = build_a2a_app("Bob", True, "http://rep.test", worker, grant_path, ledger, "token")
    request = {**dinner_request(), "schema_version": "1", "correlation_id": "m1"}
    task = asyncio.run(send(app, request))
    assert task.status.state == TaskState.TASK_STATE_FAILED and not task.artifacts
    assert task.status.message.parts[0].text == "request failed; retry later"
    assert worker.evidence.questions() == [] and worker.evidence.get("g1") is None
    assert ledger.last_evaluation("g1") is None
    with sqlite3.connect(evidence_path) as db:
        errors = db.execute("SELECT saved FROM model_traces WHERE kind LIKE '%:failure'").fetchall()
        assert len(errors) == 2 and all("PRIVATE-FAILURE-CANARY" not in error for error, in errors)
        assert all(json.loads(json.loads(error)[0]["content"])["retryable"] is True for error, in errors)
        # Only the main evaluation that finished before a note check failed is kept.
        assert db.execute("SELECT COUNT(*) FROM finished_steps").fetchone()[0] == (phase == "note")


class StepModel:
    """Counts each step's model calls; `fail` lists the calls to a step that raise a provider failure."""

    cache_identity = "model-a"

    def __init__(self, fail=None):
        self.fail, self.calls, self.active, self.most_active = fail or {}, Counter(), 0, 0

    async def complete(self, messages, tools):
        note = tools[-1]["function"]["name"] == "submit_note_check"
        step = json.loads(messages[1]["content"])["note"]["id"] if note else "evaluation"
        self.calls[step] += 1
        self.active += note
        self.most_active = max(self.most_active, self.active)
        await asyncio.sleep(0.01)
        self.active -= note
        if self.calls[step] in self.fail.get(step, ()):
            raise ModelError("all_routes_failed:test", retryable=True)
        arguments = ({"comparison": "The note has no relevant requirement.", "passage_ids": [], "field": "",
                      "owner_question": "", "status": "out_of_scope"} if note else
                     {"verdict": "acceptable", "reasons": [], "spending_assessment": {"scope": "spending_required",
                      "complete_total": True, "reason": "The fixture supplies the complete required total."}})
        return Completion(content="", finish_reason="tool_calls", provider="test", model="test", usage={}, seconds=0,
                          tool_calls=[ToolCall("finish", tools[-1]["function"]["name"], arguments)])


def noted_source(tmp_path, count):
    source = note_source(tmp_path)
    for index in range(1, count):
        (tmp_path / "notes" / f"note-{index}.md").write_text(f"Unrelated reminder {index}.", encoding="utf-8")
    return source


def test_a_failed_model_step_is_retried_once(tmp_path):
    model = StepModel({"evaluation": [1], "food": [1]})
    worker = CoordinationWorker(noted_source(tmp_path, 1), model, tmp_path / "private.sqlite")
    assert asyncio.run(worker.evaluate(dinner_request()))["verdict"] == "acceptable"
    assert model.calls == {"evaluation": 2, "food": 2}


def test_a_retried_evaluation_repeats_only_unfinished_or_changed_steps(tmp_path):
    source, path = noted_source(tmp_path, 3), tmp_path / "private.sqlite"
    failing = StepModel({"note-1": [1, 2]})
    with pytest.raises(ModelError):
        asyncio.run(CoordinationWorker(source, failing, path).evaluate(dinner_request()))
    assert failing.calls == {"evaluation": 1, "food": 1, "note-1": 2, "note-2": 1}

    def calls(identity="model-a", request=None):
        model = StepModel()
        model.cache_identity = identity
        worker = CoordinationWorker(source, model, path)
        assert asyncio.run(worker.evaluate(request or dinner_request()))["verdict"] == "acceptable"
        return dict(model.calls)

    def reordered(value):
        if isinstance(value, dict):
            return {key: reordered(value[key]) for key in reversed(value)}
        return [reordered(item) for item in value] if isinstance(value, list) else value

    assert calls() == {"note-1": 1}
    # The coordinator resends a stored message, whose object keys can come back in another order.
    assert calls(request=reordered(dinner_request())) == {}
    (tmp_path / "notes" / "note-2.md").write_text("A different reminder.", encoding="utf-8")
    assert calls() == {"evaluation": 1, "note-2": 1}
    (tmp_path / "preferences.json").write_text(json.dumps([{"id": "cap", "kind": "soft", "source": "explicit",
        "text": "Prefer under $50", "field": "cost_per_person_usd", "op": "<=", "value": 50}]))
    assert calls() == {"evaluation": 1}
    assert calls("model-b") == {"evaluation": 1, "food": 1, "note-1": 1, "note-2": 1}


def test_note_checks_run_together_within_the_bound(tmp_path):
    model = StepModel()
    asyncio.run(CoordinationWorker(noted_source(tmp_path, 7), model).evaluate(dinner_request()))
    assert model.most_active == NOTE_CHECKS_AT_ONCE and len(model.calls) == 8


def test_a_completed_missing_information_judgment_is_semantic_uncertainty(tmp_path):
    source = note_source(tmp_path)
    worker = CoordinationWorker(source, FailureModel("note", "semantic"), tmp_path / "private.sqlite")
    grant_path = tmp_path / "grants.json"
    grant_path.write_text(json.dumps({"g1": {"revision": 1, "domain": "plan", "operations": ["verdict"]}}))
    ledger = RequestLedger(tmp_path / "requests.sqlite")
    app = build_a2a_app("Bob", True, "http://rep.test", worker, grant_path, ledger, "token")
    task = asyncio.run(send(app, {**dinner_request(), "schema_version": "1", "correlation_id": "m1"}))
    assert task.status.state == TaskState.TASK_STATE_COMPLETED
    assert get_data_parts(task.artifacts[0].parts)[0]["verdict"] == "unknown"
    assert worker.evidence.questions() == [] and ledger.last_evaluation("g1") is not None


@pytest.mark.parametrize("condition,expected", [("empty", "acceptable"), ("busy", "objection"),
                                              ("hard_cost", "objection"), ("unknown_cost", "acceptable")])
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
            assert condition in ("empty", "unknown_cost")
            self.calls += 1
            return Completion(content="", finish_reason="tool_calls", provider="test", model="test", usage={}, seconds=0,
                tool_calls=[ToolCall("finish", "submit_evaluation", {"verdict": "acceptable", "reasons": [],
                    "spending_assessment": {"scope": "spending_required", "complete_total": True,
                                            "reason": "The fixture supplies the complete required total."}})])
    model = SpendingModel()
    assert asyncio.run(CoordinationWorker(source, model).evaluate(request))["verdict"] == expected
    assert model.calls == (1 if condition in ("empty", "unknown_cost") else 0)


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
                    "passage_ids": [note_passages(source.notes()[0])[0][0]["id"]], "field": "option", "owner_question": "", "status": "conflict", "firmness": "firm"})])
    model = NoteOnly()
    result = asyncio.run(CoordinationWorker(source, model).evaluate(dinner_request()))
    assert model.calls == 2 and result["verdict"] == "objection"
    assert {"category": "hard_requirement", "field": "option"} in result["reasons"]
