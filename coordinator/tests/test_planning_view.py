"""Public planning text requires durable facts and excludes private/model fields."""

import json
from copy import deepcopy

from coordinator.app.planning_view import public_planning, public_planning_events


GROUP = {"strategy_revision": 2, "active_strategy_id": "s2",
         "proposal_fields": [{"name": "start", "label": "Start time", "role": "window_start"},
                             {"name": "end", "label": "End time", "role": "window_end"},
                             {"name": "option", "label": "Option", "values": ["video", "room"]}],
         "request_fields": []}
STRATEGY = {"id": "s2", "reason": "PRIVATE MODEL REASON", "steps": [
    {"action": "propose", "proposal": {"base_version": 1, "preserve": ["start", "end"],
                                       "change": ["option"], "choice_priority": [],
                                       "time_source": {"kind": "retain"}}}]}
STEP = {"id": "s2.s0", "strategy_id": "s2", "action": "propose", "status": "done", "proposal_id": "p2",
        "parameters": {"secret": "PRIVATE STEP PARAMETERS"}, "result": {"reason": "PRIVATE RESULT"}}


def event(outcome="generated", strategy_id="s2"):
    return {"seq": 1, "kind": "planning", "strategy_id": strategy_id, "outcome": outcome,
            "text": "PRIVATE RAW EVENT", "prompt": "PRIVATE PROMPT"}


def test_public_projection_excludes_model_prose_parameters_and_unapproved_result_fields():
    view = public_planning(GROUP, [STRATEGY], [STEP])
    events = public_planning_events(GROUP, [event()], [STRATEGY], [STEP])
    assert events[0]["text"] == "Keep the time; try another option."
    assert events[0]["proposal_id"] == "p2"
    assert "PRIVATE" not in json.dumps([view, events])
    assert view["steps"][0] == {key: STEP[key] for key in ("id", "strategy_id", "action", "status", "proposal_id")}
    assert public_planning({}, [STRATEGY], [STEP])["mode"] == "strategy"


def test_research_event_sources_keep_only_canonical_public_evidence():
    source = {"candidate": "Public Resource", "url": "https://example.org/resource", "title": "Public Resource",
              "quote": "Public Resource is available.", "price": None, "price_quote": "",
              "retrieved_at": "2026-11-29T12:00:00-08:00"}
    raw = {"seq": 1, "kind": "research", "text": "Checked public sources", "sources": [
        {**source, "raw_content": "PRIVATE PAGE DUMP", "trace": "PRIVATE TRACE"}], "credentials": "PRIVATE KEY"}
    [projected] = public_planning_events(GROUP, [raw], [], [])
    assert projected["sources"] == [source] and "PRIVATE" not in json.dumps(projected)
    assert "sources" not in public_planning_events(GROUP, [event()], [], [])[0]


def test_revision_text_uses_its_recorded_strategy_and_requires_durable_admission():
    newer = deepcopy(STRATEGY)
    newer.update(id="s3")
    newer["steps"][0]["proposal"].update(preserve=["option"], change=["start", "end"])
    old = public_planning_events({**GROUP, "active_strategy_id": "s3"}, [event()], [STRATEGY, newer], [STEP])[0]
    assert old["text"] == "Keep the time; try another option."
    for strategies, steps in (([], [STEP]), ([STRATEGY], []), ([STRATEGY], [{**STEP, "strategy_id": "s3"}])):
        absent = public_planning_events(GROUP, [event()], strategies, steps)[0]
        assert absent["conversation_hidden"]
        assert "Keep" not in absent["text"]


def test_check_success_requires_the_matching_completed_verification_and_unknown_stays_unresolved():
    for status, text in (("passed", "The checks found no objections."),
                         ("unresolved", "The checks remain unresolved."),
                         ("mismatch", "The checks require a revision.")):
        step = {"strategy_id": "s2", "action": "verify", "status": "done", "result": {"status": status}}
        projected = public_planning_events(GROUP, [event(status)], [STRATEGY], [step])[0]
        assert projected["text"] == text
        assert projected.get("conversation_hidden", False) == (status == "passed")
        for invalid in ({**step, "status": "pending"}, {**step, "strategy_id": "s1"},
                        {**step, "result": {"status": "unknown"}}):
            unmatched = public_planning_events(GROUP, [event(status)], [STRATEGY], [invalid])[0]
            assert unmatched["text"] == "Planning result unavailable."
            assert unmatched["conversation_hidden"]
    unknown = public_planning_events(GROUP, [event("unknown")], [STRATEGY], [STEP])[0]
    assert unknown["text"] == "Planning result unavailable."
    assert unknown["conversation_hidden"]


def test_initial_proposal_retains_an_audit_entry_without_a_duplicate_conversation_message():
    initial = deepcopy(STRATEGY)
    initial["steps"][0]["proposal"]["base_version"] = None
    projected = public_planning_events(GROUP, [event()], [initial], [STEP])[0]
    assert projected["conversation_hidden"]
    assert projected["proposal_id"] == "p2"
    assert projected["outcome"] == "generated"


def test_reused_strategy_checks_match_their_own_proposal_and_execution():
    steps = [STEP, {"id": "s2.s1.v1", "strategy_id": "s2", "action": "verify", "status": "done",
                    "proposal_id": "p2", "result": {"status": "mismatch"}},
             {"id": "s2.s1.v2", "strategy_id": "s2", "action": "verify", "status": "done",
              "proposal_id": "p3", "result": {"status": "passed"}}]
    events = [{**event("mismatch"), "proposal_id": "p2", "step_id": "s2.s1.v1"},
              {**event("passed"), "proposal_id": "p3", "step_id": "s2.s1.v2"}]
    projected = public_planning_events(GROUP, events, [STRATEGY], steps)
    assert [item["proposal_id"] for item in projected] == ["p2", "p3"]
    assert projected[0]["text"] == "The checks require a revision."
    assert projected[1]["text"] == "The checks found no objections."
    wrong = {**events[1], "step_id": "s2.s1.v1"}
    assert public_planning_events(GROUP, [wrong], [STRATEGY], steps)[0]["conversation_hidden"]
    ambiguous = [steps[1], {**steps[1], "id": "s2.s1.v3", "proposal_id": "p4"}]
    legacy = public_planning_events(GROUP, [event("mismatch")], [STRATEGY], ambiguous)[0]
    assert legacy["conversation_hidden"] and "proposal_id" not in legacy


def test_binding_mismatch_requires_its_completed_step_and_projects_only_supplied_facts():
    proof = {"field": "selection", "price_field": "amount", "private_note": "PRIVATE PROOF",
             "rejected": [{"value": "B", "price": 22, "reasons": ["amount: strategy preserves its base value"],
                           "private_note": "PRIVATE ROW"}]}
    step = {**STEP, "result": {"status": "mismatch", "conflicts": [proof], "reason": "PRIVATE MODEL"}}
    raw = {**event("binding_mismatch"), "step_id": step["id"]}
    projected = public_planning_events(GROUP, [raw], [STRATEGY], [step])[0]
    assert projected["text"] == "No supplied option fits that revision."
    assert not projected["conversation_hidden"]
    assert "PRIVATE" not in json.dumps(projected)
    assert projected["conflicts"][0]["rejected"][0]["price"] == 22
    for invalid in ({**step, "status": "pending"}, {**step, "id": "other-step"}):
        absent = public_planning_events(GROUP, [raw], [STRATEGY], [invalid])[0]
        assert absent["conversation_hidden"] and "conflicts" not in absent
