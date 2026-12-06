"""Setup and shared corrections reject contradicted or incomplete monetary statements."""

import copy
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from coordinator.app.conversation import correction_errors
from representative.agent.intake_updates import _spending_cap, apply_draft_patch
from schemas.proposals import domains
from schemas.requests import supplied_price_quote, supplied_total_quote


DOMAINS = domains()
PLAN = DOMAINS["plan"]


@pytest.mark.parametrize("text", [
    "The cost is not $50 per person",
    "Tickets cost $50 per person, but mandatory equipment rental is extra and unknown",
    "Tickets cost $50 per person; mandatory equipment rental is extra and unknown",
    "Tickets cost $50 per person. Mandatory equipment rental is extra and unknown",
    "Dinner costs $50 per person before tax and tip",
    "Dinner costs $50 per person excluding mandatory fees",
    "The total is CAD 50 each",
    "The total is 50 minutes",
    "$50 per person is not the complete total",
    "The total is $50 per person not including tax and tip",
    "The total is USD 50 each plus $10 for mandatory equipment",
    "The total is USD 50 each plus EUR 10 in mandatory fees",
    "We used to pay $50 each.\nThe current price is unknown.",
    "Nobody pays $50 each.",
    "The price was $50 each; it is now $60 each.",
    "The total is $50 per person.\nMandatory taxes are excluded.",
    "The total is $50 per person + $10 equipment.",
    "The total is $50 per person. No extra fees are included.",
    "The total is $50 per person. No extra purchase is required, but tax is extra.",
    "The total is $50 per person. No cart rental is needed but additional fees are required.",
])
def test_incomplete_or_contradicted_totals_cannot_enter_setup_or_shared_corrections(text):
    assert supplied_total_quote(text, 50) is None
    assert supplied_total_quote(text, 50, amount_expected=True) is None
    before = {"values": {"cost_per_person_usd": None}}
    group = {"request": before, "request_fields": PLAN["request_fields"]}
    assert correction_errors(group, {"values": {"cost_per_person_usd": 50}}, text)


@pytest.mark.parametrize("text", [
    "The cost is $50 per person",
    "Dinner costs $50 each, including tax and tip",
    "Tickets cost $50 per person with no extra fees",
    "The total is USD 50, including equipment rental",
    "The complete total is $50 USD per person. No extra purchase is required.",
    "The complete total is $50 per person. No cart, rental, meal or extra purchase is required.",
    "The complete total is $50 each. No additional payments are needed.",
])
def test_complete_affirmative_totals_keep_their_evidence(text):
    assert supplied_total_quote(text, 50)


@pytest.mark.parametrize("total,unknown", [(50, False), (0, False), (None, True)])
def test_setup_review_uses_supplied_total_before_unknown_candidate_prices(total, unknown):
    from representative.agent.intake_review import _summary

    request = {"domain": "plan", "title": "Workshop", "details": "", "timezone": "America/Los_Angeles",
               "invitees": ["bob"], "values": {"activity": "Workshop", "earliest": "2030-01-10T12:00:00-08:00",
               "latest": "2030-01-10T16:00:00-08:00", "spending_scope": "spending_required",
               "options": [{"value": "Studio A", "price": None}, {"value": "Studio B", "price": None}],
               "cost_per_person_usd": total}}
    review = _summary(request, PLAN, set(), [{"id": "bob", "name": "Bob"}])
    assert ("Costs remain unknown" in review) is unknown
    if total is not None:
        assert f"${total:.2f} per person" in review


@pytest.mark.parametrize("text", ["The budget is CAD 50 each", "My budget is 50 minutes"])
@pytest.mark.parametrize("model_patch", [{}, {"budget_cap_usd": 50}])
def test_wrong_currency_or_unit_cannot_replace_saved_usd_budget(text, model_patch):
    assert _spending_cap(text) is None
    before = {"domain": "plan", "title": "A plan", "details": "", "timezone": "America/Los_Angeles",
              "invitees": ["bob"], "values": {"activity": "Meet", "budget_cap_usd": 100}}
    after, _ = apply_draft_patch(DOMAINS, copy.deepcopy(before), set(), {"values": model_patch},
                                text, text, [{"id": "bob", "name": "Bob"}],
                                datetime(2030, 1, 7, tzinfo=ZoneInfo("America/Los_Angeles")))
    assert after["values"]["budget_cap_usd"] == 100


def test_scaled_budget_remains_supported():
    assert _spending_cap("My budget is $4k per person") == 4000


def test_candidate_price_cannot_borrow_other_places_complete_evidence():
    text = ("Willow Table costs $50 per person before tax.\n"
            "Cedar Kitchen costs $50 per person including tax.")
    assert supplied_price_quote(text, "Willow Table", 50, ["Willow Table", "Cedar Kitchen"]) is None
    assert supplied_price_quote(text, "Cedar Kitchen", 50, ["Willow Table", "Cedar Kitchen"])
    before = {"values": {"options": [{"value": "Willow Table", "price": None}]}}
    group = {"request": before, "request_fields": PLAN["request_fields"]}
    assert correction_errors(group, {"values": {"options": [{"value": "Willow Table", "price": 50}]}}, text)


@pytest.mark.parametrize("text", [
    "Willow Table costs $50 per person.\nMandatory equipment rental is extra and unknown.",
    "Willow Table costs $50 per person.\nActually Willow Table does not cost $50; it costs $60 each.",
])
def test_same_candidate_price_retains_whole_message_qualifiers_and_latest_assertion(text):
    assert supplied_price_quote(text, "Willow Table", 50) is None
    before = {"domain": "plan", "title": "A plan", "details": "", "timezone": "America/Los_Angeles",
              "invitees": ["bob"], "values": {"activity": "Meet", "options": [{"value": "Willow Table", "price": None}]}}
    patch = {"values": {"options": [{"value": "Willow Table", "price": 50}]},
             "price_quotes": {"Willow Table": "Willow Table costs $50 per person."}}
    after, _ = apply_draft_patch(DOMAINS, before, set(), patch, text, text, [{"id": "bob", "name": "Bob"}],
                                datetime(2030, 1, 7, tzinfo=ZoneInfo("America/Los_Angeles")))
    assert after["values"]["options"][0]["price"] is None
    assert correction_errors({"request": before, "request_fields": PLAN["request_fields"]}, after | {
        "values": {"options": [{"value": "Willow Table", "price": 50}]}}, text)
