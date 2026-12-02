"""A check whose model keeps calling tools stops at the model-call bound and fails cleanly."""

import asyncio
import json
import shutil
import sys
from pathlib import Path

import pytest
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types

PLUGIN = Path(__file__).resolve().parents[1]
ROOT = PLUGIN.parents[1]
sys.path[:0] = [str(PLUGIN), str(ROOT)]

import evaluator  # noqa: E402
from evaluator import EvaluationLimitReached, Evaluator, OwnerRecords  # noqa: E402
from personal_context import PrivateEvidence  # noqa: E402

from schemas.proposals import domains  # noqa: E402

FIELDS = domains()["plan"]["proposal_fields"]
RULE = {"id": "video-only", "kind": "hard", "source": "explicit", "text": "Joins study sessions by video call only.",
        "domain": "plan", "scope": "Study sessions"}
REQUEST = {"schema_version": "1", "message_id": "m1", "group_id": "g1", "type": "EvaluateProposal",
           "proposal_id": "g1-v1", "proposal_version": 1, "domain": "plan", "group_purpose": "Study", "fields": FIELDS,
           "terms": {"activity": "Study together", "start": "2030-01-08T18:00:00-08:00",
                     "end": "2030-01-08T20:00:00-08:00", "spending_scope": "no_spending", "option": "Video call",
                     "plan": "Study by video call.", "cost_per_person_usd": 0}}


class ScriptedModel(BaseLlm):
    model: str = "controlled-simulated-model"
    script: list = []
    seen: list = []

    async def generate_content_async(self, llm_request, stream=False):
        index = len(self.seen)
        self.seen.append(llm_request)
        name, args = self.script[min(index, len(self.script) - 1)]
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part.from_function_call(name=name, args=args)]))


def make_evaluator(tmp_path, script) -> Evaluator:
    persona = ROOT / "data" / "personas" / "dave"
    for name in ("profile.json", "calendar.ics"):
        shutil.copy(persona / name, tmp_path)
    (tmp_path / "preferences.json").write_text(json.dumps({"revision": 1, "preferences": [RULE]}))
    instance = Evaluator.__new__(Evaluator)
    instance.records = OwnerRecords(tmp_path)
    instance.evidence = PrivateEvidence(tmp_path)
    instance.model_name = "configured/model"
    instance.model = ScriptedModel(script=script, seen=[])
    return instance


def test_a_model_that_keeps_calling_a_tool_stops_at_the_bound(tmp_path):
    instance = make_evaluator(tmp_path, [("get_preferences", {})])
    with pytest.raises(EvaluationLimitReached):
        asyncio.run(instance.evaluate(REQUEST))
    assert len(instance.model.seen) == evaluator.MAX_MODEL_CALLS
    outcome = [json.loads(line) for line in (tmp_path / "model_calls.jsonl").read_text().splitlines()][-1]
    assert outcome["event"] == "adk_outcome" and outcome["outcome"] == "call_limit"


def test_an_invented_rule_field_is_rejected_with_the_valid_field_names(tmp_path):
    judgment = {"preference_id": "video-only", "applies": False, "resolution": "checked", "violates": False,
                "comparison": "not a study session", "field": "duration"}
    instance = make_evaluator(tmp_path, [("check_owner_requirements", {"assessments": [judgment]}),
                                         ("check_owner_requirements", {"assessments": [{**judgment, "field": ""}]}),
                                         ("submit_evaluation", {"verdict": "acceptable", "reasons": []})])
    result = asyncio.run(instance.evaluate(REQUEST))
    error = instance.model.seen[1].contents[-1].parts[0].function_response.response["error"]
    assert "duration" in error and "cost_per_person_usd" in error
    assert result["verdict"] == "acceptable" and len(instance.model.seen) == 3
