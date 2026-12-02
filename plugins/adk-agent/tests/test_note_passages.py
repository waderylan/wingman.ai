"""The plug-in selects private source IDs and retains original evidence across restarts."""

import asyncio
import json
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import evaluator
from personal_context import PrivateEvidence
from schemas.proposals import domains


def test_note_selection_is_grounded_cached_and_invalidated_by_terms_or_content(tmp_path, monkeypatch):
    (tmp_path / "profile.json").write_text(json.dumps({"name": "Dave", "timezone": "America/Los_Angeles"}))
    (tmp_path / "preferences.json").write_text(json.dumps({"revision": 1, "preferences": []}))
    (tmp_path / "calendar.ics").write_text("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n")
    (tmp_path / "notes").mkdir()
    note_path = tmp_path / "notes" / "quiet.md"
    text = "For amplified audio activities I must finish by 6pm Los Angeles time."
    note_path.write_text(text)
    calls = []

    class Runner:
        def __init__(self, agent, **kwargs):
            self.agent, self.session_service = agent, self

        async def create_session(self, **kwargs):
            return SimpleNamespace(id="session")

        async def run_async(self, new_message, **kwargs):
            data = json.loads(new_message.parts[0].text)
            tool = self.agent.tools[0]
            assert "quote" not in tool.__annotations__ and "selection" not in tool.__annotations__
            selected = {"status": "conflict", "firmness": "firm",
                "comparison": 'The requirement "' + text + '" is violated.',
                "passage_ids": [data["note"]["passages"][0]["id"]], "field": "end", "owner_question": ""}
            assert tool(**selected, tool_context=SimpleNamespace(actions=SimpleNamespace())) == {"status": "submitted"}
            calls.append(data["terms"])
            yield SimpleNamespace(author="note_check", id="event", usage_metadata=SimpleNamespace(total_token_count=7))

        async def close(self):
            pass

    monkeypatch.setattr(evaluator, "InMemoryRunner", Runner)

    def instance():
        result = evaluator.Evaluator.__new__(evaluator.Evaluator)
        result.records = evaluator.OwnerRecords(tmp_path)
        result.evidence = PrivateEvidence(tmp_path)
        result.model, result.model_name = "test-model", "test-model"
        result.model_identity = "test-model-settings"
        return result

    request = {"group_id": "g", "message_id": "m", "type": "EvaluateProposal", "proposal_id": "p", "proposal_version": 1,
               "domain": "plan", "group_purpose": "Amplified audio recording", "fields": domains()["plan"]["proposal_fields"],
               "terms": {"activity": "Foley sound effects", "start": "2030-01-15T19:00:00-08:00", "end": "2030-01-15T20:00:00-08:00",
                         "plan": "Record amplified sound effects at home.", "spending_scope": "no_required_spending", "cost_per_person_usd": None}}
    first = instance()
    checks, count, tokens = asyncio.run(first._check_notes(request))
    assert (count, tokens) == (1, 7) and checks[0]["evidence"][0]["quote"] == text
    restarted = instance()
    assert asyncio.run(restarted._check_notes(request))[1:] == (0, 0)
    changed_terms = {**request, "terms": {**request["terms"], "end": "2030-01-15T21:00:00-08:00"}}
    assert asyncio.run(restarted._check_notes(changed_terms))[1] == 1
    revision = restarted.records.revision()
    note_path.write_text(text + " Another condition.")
    assert restarted.records.revision() != revision
    assert asyncio.run(restarted._check_notes(request))[1] == 1
    assert len(calls) == 3
    result = evaluator.reconcile(restarted.records, request, {"verdict": "acceptable", "reasons": [],
        "_note_checks": checks, "note_evidence": evaluator.note_evidence(checks)})
    assert result["verdict"] == "unknown"  # Stale source judgments require a fresh check.


@pytest.mark.parametrize("outcome", ["provider_failure", "invalid_result", "missing_information"])
def test_operational_note_failures_propagate_and_only_valid_judgments_become_uncertain(tmp_path, outcome):
    note = {"id": "condition", "title": "Condition", "content": "Use a suitable space for this activity."}
    instance = evaluator.Evaluator.__new__(evaluator.Evaluator)
    instance.records = SimpleNamespace(dir=tmp_path, notes=lambda: [note])
    instance.evidence = PrivateEvidence(tmp_path)
    instance.model, instance.model_name, instance.model_identity = "test-model", "test-model", "test-settings"
    request = {"group_id": "g", "message_id": "m", "proposal_id": "p", "proposal_version": 1,
               "domain": "plan", "group_purpose": "Shared activity", "fields": domains()["plan"]["proposal_fields"],
               "terms": {"activity": "Shared activity", "plan": "Use the proposed space.",
                         "start": "2030-01-15T19:00:00-08:00", "end": "2030-01-15T20:00:00-08:00",
                         "spending_scope": "no_required_spending", "cost_per_person_usd": None}}
    async def run(agent, *args):
        if outcome == "provider_failure":
            raise RuntimeError("PRIVATE-FAILURE-CANARY")
        if outcome == "missing_information":
            assert agent.tools[0](comparison="The relevant space specification is not available.",
                passage_ids=[], field="plan", owner_question="", status="missing_information", firmness="none",
                tool_context=SimpleNamespace(actions=SimpleNamespace())) == {"status": "submitted"}
        return 1, 7
    instance._run = run
    if outcome == "missing_information":
        checks, calls, tokens = asyncio.run(instance._check_notes(request))
        assert checks[0]["status"] == "uncertain" and (calls, tokens) == (1, 7)
    else:
        with pytest.raises(RuntimeError):
            asyncio.run(instance._check_notes(request))
    with sqlite3.connect(instance.evidence.path) as db:
        diagnostics = db.execute("SELECT data FROM model_traces WHERE kind LIKE '%:failure'").fetchall()
        assert len(diagnostics) == (0 if outcome == "missing_information" else 1)
        assert "PRIVATE-FAILURE-CANARY" not in json.dumps(diagnostics)
        assert db.execute("SELECT COUNT(*) FROM note_checks").fetchone()[0] == 0


@pytest.mark.parametrize("with_note", [False, True])
def test_empty_rules_skip_primary_model_but_keep_note_and_financial_checks(tmp_path, with_note):
    (tmp_path / "profile.json").write_text(json.dumps({"name": "Dave", "timezone": "UTC"}))
    (tmp_path / "preferences.json").write_text(json.dumps({"revision": 1, "preferences": []}))
    (tmp_path / "calendar.ics").write_text("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n")
    if with_note:
        (tmp_path / "notes").mkdir()
        (tmp_path / "notes" / "condition.md").write_text("Use a suitable space for the activity.")
    instance = evaluator.Evaluator.__new__(evaluator.Evaluator)
    instance.records, instance.evidence = evaluator.OwnerRecords(tmp_path), PrivateEvidence(tmp_path)
    instance.model, instance.model_name, instance.model_identity = "test-model", "test-model", "test-settings"
    request = {"group_id": "g", "message_id": "m", "proposal_id": "p", "proposal_version": 1,
               "domain": "plan", "group_purpose": "Shared activity", "fields": domains()["plan"]["proposal_fields"],
               "terms": {"activity": "Shared activity", "plan": "Use the proposed space.",
                         "start": "2030-01-15T19:00:00+00:00", "end": "2030-01-15T20:00:00+00:00",
                         "spending_scope": "no_required_spending", "cost_per_person_usd": None}}
    calls = []
    async def run(agent, *args):
        assert agent.name == "note_check"
        calls.append(agent.name)
        assert agent.tools[0](comparison="The specified space meets the stated condition.", passage_ids=[],
            field="", owner_question="", status="satisfied", firmness="none",
            tool_context=SimpleNamespace(actions=SimpleNamespace())) == {"status": "submitted"}
        return 1, 7
    instance._run = run
    result = asyncio.run(instance.evaluate(request))
    assert result["verdict"] == "acceptable" and result["model_calls"] == int(with_note)
    assert calls == (["note_check"] if with_note else [])
    request["terms"]["spending_scope"] = "spending_required"
    assert asyncio.run(instance.evaluate(request))["verdict"] == "unknown"
