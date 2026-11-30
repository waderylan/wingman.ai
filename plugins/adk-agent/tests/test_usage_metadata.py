"""ADK event usage is owner-local and never presented as complete physical-attempt accounting."""

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from google.genai import types

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import evaluator


@pytest.mark.parametrize("fail", [False, True])
def test_usage_metadata_records_observed_events_and_unknown_usage(tmp_path, monkeypatch, fail):
    class Runner:
        closed = False

        def __init__(self, **kwargs):
            self.session_service = self

        async def create_session(self, **kwargs):
            return SimpleNamespace(id="session")

        async def run_async(self, **kwargs):
            for index, usage in enumerate([
                types.GenerateContentResponseUsageMetadata(prompt_token_count=5, candidates_token_count=2,
                                                           total_token_count=7),
                types.GenerateContentResponseUsageMetadata(prompt_token_count=3),
            ]):
                yield SimpleNamespace(author="personal_agent", id=f"event-{index}", usage_metadata=usage,
                                      content="PRIVATE MODEL CONTENT")
            if fail:
                raise RuntimeError("PRIVATE EXCEPTION")

        async def close(self):
            Runner.closed = True

    monkeypatch.setattr(evaluator, "InMemoryRunner", Runner)
    monkeypatch.setattr(evaluator, "reconcile", lambda *args: {"verdict": "acceptable", "reasons": []})
    instance = evaluator.Evaluator.__new__(evaluator.Evaluator)
    instance.records = SimpleNamespace(dir=tmp_path, notes=lambda: [], preferences=lambda domain: [
        {"id": "fee", "kind": "soft", "source": "explicit", "text": "Prefer under $40", "field": "cost_per_person_usd", "op": "<=", "value": 40}])
    instance.model_name = "configured/model"
    instance.agent = lambda request, submitted: submitted.update(verdict="acceptable", reasons=[])
    instance.evidence = SimpleNamespace(save=lambda *args: None)
    request = {"group_id": "group", "message_id": "message", "type": "EvaluateProposal",
               "proposal_version": 1, "group_purpose": "Test", "fields": [], "terms": {"private": "PRIVATE REQUEST"}}
    if fail:
        with pytest.raises(RuntimeError):
            asyncio.run(instance.evaluate(request))
    else:
        result = asyncio.run(instance.evaluate(request))
        assert result["model_calls"] == 2 and result["tokens"] is None
    path = tmp_path / "model_calls.jsonl"
    entries = [json.loads(line) for line in path.read_text().splitlines()]
    assert [entry["event"] for entry in entries] == ["adk_intent", "adk_usage", "adk_usage", "adk_outcome"]
    assert entries[-1]["outcome"] == ("unknown" if fail else "completed")
    assert entries[1]["total_tokens"] == 7 and entries[2]["total_tokens"] is None
    assert all(entry["underlying_attempts"] == "unmeasured" and entry["group_id"] == "group" and
               entry["message_id"] == "message" for entry in entries)
    assert "PRIVATE" not in path.read_text()
    assert Runner.closed
