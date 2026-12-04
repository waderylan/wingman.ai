"""Source identifiers preserve private-note evidence without model quote copying."""

import asyncio
import json

import pytest

from representative.a2a_adapter.worker import CoordinationWorker
from schemas import notes
from representative.disclosure.gate import release
from representative.tests.test_worker import ScriptedModel, dinner_request, note_source
from schemas.notes import (MAX_PASSAGES, PASSAGE_CHARS, compile_note_check, note_check_key,
                           note_check_schema, note_passages)


def selection(note, **changes):
    return {"status": "conflict", "firmness": "firm", "comparison": "The exact proposed end violates the stated deadline.",
            "passage_ids": [note_passages(note)[0][0]["id"]], "field": "end", "owner_question": "", **changes}


def test_conflict_uses_original_text_even_when_comparison_wraps_the_quote(tmp_path):
    source = note_source(tmp_path)
    text = 'For any group activity using amplified audio, I must finish by 6pm Los Angeles time.'
    (tmp_path / "notes" / "food.md").write_text(text)
    note = source.notes()[0]
    request = dinner_request()
    request["group_purpose"] = "Make amplified Foley sound effects"
    request["terms"].update(activity="Make Foley sound effects", plan="Use amplified audio at home.",
                            start="2030-01-15T19:00:00-08:00", end="2030-01-15T20:00:00-08:00")
    arguments = selection(note, comparison='The requirement "' + text + '" is violated by the 8pm end.')
    schema = note_check_schema(request["fields"], note_passages(note)[0])
    assert "quote" not in schema["properties"] and schema["additionalProperties"] is False
    model = ScriptedModel([[("submit_note_check", arguments)]])
    worker = CoordinationWorker(source, model, tmp_path / "private.sqlite")
    result = asyncio.run(worker.evaluate(request))
    assert result["verdict"] == "objection" and result["note_evidence"][0]["quote"] == text
    assert result["note_evidence"][0]["passage_id"] == arguments["passage_ids"][0]
    assert result["reasons"] == [{"category": "schedule_conflict"}]
    assert worker.private_evaluation(request["group_id"])["sources"][0]["quote"] == text
    public = release(request, result, {"revision": 1, "operations": ["verdict", "reason_categories"]}, "0" * 16)
    assert text not in json.dumps(public) and arguments["passage_ids"][0] not in json.dumps(public)


def test_a_conflict_without_a_stated_firmness_is_refused_not_treated_as_firm(tmp_path):
    note = note_source(tmp_path).notes()[0]
    with pytest.raises(ValueError, match="firmness"):
        compile_note_check(note, dinner_request(), selection(note, firmness="none"))
    assert compile_note_check(note, dinner_request(), selection(note, firmness="flexible"))["evidence"][0]["firmness"] == "flexible"


def test_a_passage_keeps_its_id_when_another_line_of_the_note_is_edited():
    note = {"id": "n", "content": "I dont like coffee.\nBuy milk.\nBuy milk."}
    passages, complete = note_passages(note)
    assert complete and [p["quote"] for p in passages] == ["I dont like coffee.", "Buy milk.", "Buy milk."]
    assert len({p["id"] for p in passages}) == 3
    edited, _ = note_passages({"id": "n", "content": "I dont like coffee.\nBuy eggs.\nBuy milk.\nBuy milk."})
    assert edited[0]["id"] == passages[0]["id"]


def test_source_ids_are_stable_and_change_with_note_content(tmp_path):
    note = note_source(tmp_path).notes()[0]
    passages, complete = note_passages(note)
    assert complete and passages == note_passages(note)[0]
    changed = {**note, "content": note["content"] + " New requirement."}
    assert passages[0]["id"] != note_passages(changed)[0][0]["id"]
    with pytest.raises(ValueError):
        compile_note_check(changed, dinner_request(), selection(note))


def test_cached_judgments_bind_to_exact_terms_note_and_question_answers(tmp_path):
    note, request = note_source(tmp_path).notes()[0], dinner_request()
    key = note_check_key(request, note, [], ["model"])
    assert key != note_check_key({**request, "terms": {**request["terms"], "plan": "Changed terms"}}, note, [], ["model"])
    assert key != note_check_key(request, {**note, "content": note["content"] + " changed"}, [], ["model"])
    assert key != note_check_key(request, note, [{"answer": "Yes"}], ["model"])
    assert key != note_check_key(request, note, [], ["other-model"])


def test_cached_judgments_are_not_reused_after_the_note_check_instructions_change(tmp_path, monkeypatch):
    note, request = note_source(tmp_path).notes()[0], dinner_request()
    key = note_check_key(request, note, [], ["model"])
    monkeypatch.setattr(notes, "NOTE_CHECK_PROMPT", notes.NOTE_CHECK_PROMPT + " Changed.")
    assert note_check_key(request, note, [], ["model"]) != key


def test_instructions_treat_hedged_dislikes_and_routines_as_flexible_conflicts():
    prompt = " ".join(notes.NOTE_CHECK_PROMPT.split())
    assert "A mild, hedged or tolerated dislike is still a preference" in prompt
    assert "a routine the owner usually keeps" in prompt and "never satisfied or out_of_scope" in prompt
    assert "Not a conflict: a note about a different activity or time" in prompt
    assert "the absolute wording decides" in prompt


def test_incomplete_note_cannot_establish_acceptance_or_lose_known_conflict(tmp_path):
    note = {**note_source(tmp_path).notes()[0], "content": "a" * (MAX_PASSAGES * PASSAGE_CHARS + 1)}
    passages, complete = note_passages(note)
    assert not complete and len(passages) == MAX_PASSAGES and all(len(p["quote"]) <= PASSAGE_CHARS for p in passages)
    assert compile_note_check(note, dinner_request(), selection(note, status="out_of_scope"))["status"] == "uncertain"
    assert compile_note_check(note, dinner_request(), selection(note))["status"] == "conflict"


def test_uncertain_applicability_cannot_become_an_out_of_scope_waiver(tmp_path):
    note = note_source(tmp_path).notes()[0]
    result = compile_note_check(note, dinner_request(), selection(note, status="owner_input", owner_question="Does this requirement apply to these arrangements?"))
    assert result["status"] == "uncertain" and result["owner_question"]


def test_question_needs_a_source_and_status_follows_the_factual_fields(tmp_path):
    note = note_source(tmp_path).notes()[0]
    schema = note_check_schema(dinner_request()["fields"], note_passages(note)[0])
    assert list(schema["properties"])[0:2] == ["comparison", "passage_ids"]
    assert list(schema["properties"])[-1] == "status" and "status" in schema["required"]
    with pytest.raises(ValueError, match="source passage"):
        compile_note_check(note, dinner_request(), selection(note, status="owner_input", passage_ids=[],
                           owner_question="Does this condition apply to these exact arrangements?"))


@pytest.mark.parametrize("changed", ["terms", "private_note", "public_purpose"])
def test_owner_answer_resolves_same_terms_across_versions_and_restart_but_conditions_stay_bound(tmp_path, changed):
    source = note_source(tmp_path)
    (tmp_path / "notes" / "food.md").write_text("My reference collection has handling limits that depend on the material.")
    request = dinner_request()
    request["group_purpose"] = "Review the reference collection together"
    request["terms"].update(activity="Review reference materials", plan="Compare the selected materials at home.",
                            spending_scope="no_required_spending", cost_per_person_usd=None)
    question = "Do the collection handling limits apply to these selected materials?"
    answer_text = "For these selected materials, no additional restriction applies."
    def ask():
        return selection(source.notes()[0], status="owner_input", field="plan", owner_question=question,
                         comparison="The note states conditional handling limits; the owner knows which materials these are.")
    path = tmp_path / "private.sqlite"
    first = CoordinationWorker(source, ScriptedModel([
        [("submit_note_check", ask())]]), path)
    assert asyncio.run(first.evaluate(request))["verdict"] == "owner_input_required"
    pending = first.evidence.questions(request["group_id"])[0]
    first.evidence.answer(pending["id"], answer_text)

    class ContinueModel(ScriptedModel):
        async def complete(self, messages, tools):
            data = json.loads(messages[1]["content"])
            assert data["owner_answers"] == [{"field": "plan", "question": question, "answer": answer_text}]
            if len(messages) > 2:
                assert "already answered" in messages[-1]["content"]
            return await super().complete(messages, tools)

    second_request = {**request, "proposal_id": "g1-v2", "proposal_version": 2}
    second = CoordinationWorker(source, ContinueModel([
        [("submit_note_check", ask())],
        [("submit_note_check", selection(source.notes()[0], status="out_of_scope", field="plan",
            comparison="The owner's answer resolves the conditional restriction for these exact materials."))]]), path)
    assert asyncio.run(second.evaluate(second_request))["verdict"] == "acceptable"
    assert second.evidence.questions(request["group_id"]) == []
    assert second.evidence.questions(request["group_id"], False)[0]["status"] == "answered"

    # A fresh worker uses the durable answer and checked note without another question.
    class NoCalls(ScriptedModel):
        def __init__(self): super().__init__([])
        async def complete(self, messages, tools):
            assert [tool["function"]["name"] for tool in tools] != ["submit_note_check"]
            return await super().complete(messages, tools)
    restarted = CoordinationWorker(source, NoCalls(), path)
    third_request = {**request, "proposal_id": "g1-v3", "proposal_version": 3}
    assert asyncio.run(restarted.evaluate(third_request))["verdict"] == "acceptable"

    fourth_request = {**request, "proposal_id": "g1-v4", "proposal_version": 4,
                      "terms": {**request["terms"]}}
    if changed == "terms":
        fourth_request["terms"]["plan"] = "Compare a different set of materials at home."
    elif changed == "private_note":
        (tmp_path / "notes" / "food.md").write_text(source.notes()[0]["content"] + " A new condition applies to originals.")
    else:
        fourth_request["group_purpose"] = "Review the original reference collection with a different group purpose"
    fresh = CoordinationWorker(source, ScriptedModel([
        [("submit_note_check", ask())]]), path)
    assert fresh.owner_answers(fourth_request) == []
    assert asyncio.run(fresh.evaluate(fourth_request))["verdict"] == "owner_input_required"
    current = fresh.evidence.questions(request["group_id"])[0]
    assert current["proposal_id"] == "g1-v4" and current["id"] != pending["id"]
