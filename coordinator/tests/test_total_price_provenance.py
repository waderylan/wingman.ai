"""Owner total-price evidence stays distinct from budgets and unrelated short replies."""

import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from coordinator.app.conversation import correction_errors
from representative.agent.intake import Intake
from representative.models.client import Completion, ToolCall
from schemas.proposals import domains
from schemas.requests import supplied_total_quote


@pytest.mark.parametrize("text", [
    "Keep the budget at $50 per person",
    "The total must not exceed $50 per person",
    "Keep the cost below $50",
    "Do not spend more than $50",
    "$50 max",
    "Cap the whole required cost at $50 per person.",
    "The budget for the complete total is $50 each.",
    "Limit our entire activity fee to $50 per person.",
])
@pytest.mark.parametrize("expected", [False, True])
def test_a_ceiling_never_supplies_a_total_even_after_a_price_question(text, expected):
    assert supplied_total_quote(text, 50, amount_expected=expected) is None
    definition = domains()["plan"]
    group = {"domain": "plan", "request_fields": definition["request_fields"],
             "request": {"values": {"activity": "Dinner", "budget_cap_usd": 50}}}
    candidate = {"values": {**group["request"]["values"], "cost_per_person_usd": 50}}
    assert correction_errors(group, candidate, text)


def test_a_legitimate_price_can_equal_the_budget_ceiling():
    text = "The total is $50 per person; keep the budget at $50 per person."
    assert supplied_total_quote(text, 50)


def test_explicit_per_person_currency_amount_is_a_price_without_a_pending_question():
    assert supplied_total_quote("Dinner is $32 each including tax and tip.", 32)
    assert supplied_total_quote("We each pay 32 dollars.", 32)
    assert supplied_total_quote("Dinner should be under $32 each.", 32) is None


@pytest.mark.parametrize("text", ["The total is EUR 32 per person.", "The fee is £32 each.",
                                  "The total is 32 minutes.", "There are 32 people in total."])
def test_currency_or_quantity_does_not_supply_a_usd_total(text):
    assert supplied_total_quote(text, 32, amount_expected=True) is None


def test_explicit_usd_conversion_must_match_the_asserted_amount():
    text = "The total is EUR 32, equivalent to USD 35 per person."
    assert supplied_total_quote(text, 32, amount_expected=True) is None
    assert supplied_total_quote(text, 35, amount_expected=True)


@pytest.mark.parametrize("text", [
    "The maximum total is $50 per person.",
    "Keep the budget at $50 per person",
    "The fee is $50 per item",
])
def test_total_provenance_evaluates_the_complete_owner_clause(text):
    assert supplied_total_quote(text, 50, amount_expected=True) is None


@pytest.mark.parametrize("unknown_fields,accepted", [(["cost_per_person_usd"], True), (["spending_scope"], False), ([], False)])
def test_shared_short_price_reply_uses_current_unknown_field_context(unknown_fields, accepted):
    definition = domains()["plan"]
    group = {"domain": "plan", "request_fields": definition["request_fields"], "unknown_fields": unknown_fields,
             "request": {"values": {"activity": "Dinner", "budget_cap_usd": 60}}}
    candidate = {"values": {**group["request"]["values"], "cost_per_person_usd": 50}}
    errors = correction_errors(group, candidate, "$50", latest_text="$50")
    assert (not errors) is accepted


@pytest.mark.parametrize("text", ["50", "$50", "50 each"])
def test_terse_amounts_require_a_persisted_question_for_the_total(text):
    assert supplied_total_quote(text, 50) is None
    assert supplied_total_quote(text, 50, amount_expected=True)


class PriceAnswerModel:
    def __init__(self, question_field):
        self.question_field = question_field
        self.turns = 0

    async def complete(self, messages, tools):
        self.turns += 1
        properties = tools[0]["function"]["parameters"]["properties"]["values"]["properties"]
        values = dict.fromkeys(properties)
        if self.turns == 1:
            values.update(activity="Dinner", earliest="2030-01-10T18:00", latest="2030-01-10T21:00")
            arguments = {"values": values, "people_changes": {"add": ["bob"], "remove": []}, "search_requested": False,
                         "question_answer": "What is the total per person?" if self.question_field == "cost_per_person_usd" else "What is your budget per person?",
                         "question_fields": [self.question_field]}
        else:
            values["cost_per_person_usd"] = 50
            if self.question_field == "budget_cap_usd":
                values["budget_cap_usd"] = 50
            arguments = {"values": values, "search_requested": False}
        arguments["context_edits"] = []
        arguments["duration_quote"] = None
        arguments.setdefault("people_changes", {"add": [], "remove": []})
        arguments["rename_title"] = False
        arguments["action"] = "continue"
        arguments["needs_clarification"] = bool(arguments.get("question_fields"))
        return Completion(content="", tool_calls=[ToolCall("draft", "update_draft", arguments)],
                          finish_reason="tool_calls", provider="simulated", model="simulated", usage={}, seconds=0)


@pytest.mark.parametrize("question_field,accepted", [("cost_per_person_usd", True), ("budget_cap_usd", False)])
def test_actual_intake_binds_a_short_price_reply_to_the_persisted_question(tmp_path, monkeypatch, question_field, accepted):
    import representative.agent.intake as intake_module

    profile = {"id": "alice", "name": "Alice", "timezone": "America/Los_Angeles"}
    now = datetime(2026, 11, 29, 12, tzinfo=ZoneInfo(profile["timezone"]))
    monkeypatch.setattr(intake_module, "current_time", lambda zone: now.astimezone(zone))
    users = [{"id": "alice", "name": "Alice"}, {"id": "bob", "name": "Bob"}]
    path = tmp_path / "intake"
    model = PriceAnswerModel(question_field)
    first = Intake(profile, domains(), model, path)
    initial = asyncio.run(first.reply(None, "Plan dinner with Bob January 10, 2030, from 6pm to 9pm.", users))
    assert not initial["ready"] and initial["reply"].endswith("?")
    saved = first.transcript(initial["draft_id"])[-1]
    assert saved["pending_fields"] == [question_field]

    restarted = Intake(profile, domains(), model, path)
    response = asyncio.run(restarted.reply(initial["draft_id"], "50", users))
    total = response["request"]["values"].get("cost_per_person_usd")
    assert (total == 50) is accepted
    if not accepted:
        assert response["request"]["values"]["budget_cap_usd"] == 50
