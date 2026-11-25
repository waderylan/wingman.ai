import asyncio
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from representative.agent import intake as intake_module
from representative.agent.intake import Intake, request_problems
from representative.agent.owner_chat import plain
from representative.models.client import Completion, ToolCall

ROOT = Path(__file__).resolve().parents[2]
DOMAINS = {p.stem: json.loads(p.read_text()) for p in (ROOT / "domains").glob("*.json")}
PROFILE = {"id": "alice", "name": "Alice", "timezone": "America/Los_Angeles"}
USERS = [{"id": p, "name": p.title()} for p in ("alice", "bob", "carol", "dave")]
NOW = datetime(2026, 11, 24, 18, 0, tzinfo=ZoneInfo(PROFILE["timezone"]))


class Model:
    def __init__(self, *patches):
        self.patches = list(patches)
        self.calls = []

    async def complete(self, messages, tools):
        self.calls.append((messages, tools))
        patch = self.patches.pop(0)
        return Completion(content="", tool_calls=[ToolCall("draft", "update_draft", patch)],
                          finish_reason="tool_calls", provider="test", model="test", usage={}, seconds=0)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(intake_module, "current_time", lambda zone: NOW.astimezone(zone))


def chat(tmp_path, model):
    return Intake(PROFILE, DOMAINS, model, tmp_path)


def turn(agent, text, draft=None):
    return asyncio.run(agent.reply(draft, text, USERS))


def test_partial_draft_survives_restart_and_the_ski_flow_uses_nights_person_budget_and_unknown_prices(tmp_path):
    first_model = Model({"domain": "weekend-trip", "title": "Ski trip", "details": "ski trip this weekend", "invitees": ["bob", "carol", "dave"],
                         "values": {"night_count": None, "budget_cap_usd": None, "travel_modes": []},
                         "reply": "Which type of activity do you mean?"})
    first = turn(chat(tmp_path, first_model), "ski trip this weekend")
    assert not first["ready"]
    assert first["request"]["domain"] == "weekend-trip"
    assert first["request"]["invitees"] == []
    assert first["missing"] == ["People", "Destinations", "Nights"]
    assert first["reply"] == "Who's coming? Which destinations are you considering?"
    assert first["request"]["values"] == {"earliest": "2026-11-27T00:00:00-08:00", "latest": "2026-11-30T00:00:00-08:00"}
    assert first["date_only"] == ["earliest", "latest"]
    prompt = first_model.calls[0][0][0]["content"]
    assert '"role": "duration"' in prompt and '"unit": "nights"' in prompt and '"constrains"' in prompt
    assert [t["function"]["name"] for t in first_model.calls[0][1]] == ["update_draft"]

    second = turn(chat(tmp_path, Model({"values": {
        "destinations": [{"value": "Winter Park", "price": 4000}, {"value": "Whistler", "price": 4000}],
        "budget_cap_usd": 4000, "travel_modes": ["drive"], "night_count": 1},
        "price_quotes": {"Winter Park": "winter park or whistler, $4000 a person", "Whistler": "winter park or whistler, $4000 a person"},
        "reply": "Please give ISO-8601 timestamps."})),
        "winter park or whistler, $4000 a person, drive, 1 night", first["draft_id"])
    assert second["missing"] == ["People"]
    assert second["reply"] == "Who's coming?"
    values = second["request"]["values"]
    assert values["budget_cap_usd"] == 4000 and values["night_count"] == 1
    assert values["destinations"] == [{"value": "Winter Park", "price": None}, {"value": "Whistler", "price": None}]
    assert "duration_minutes" not in values

    third = turn(chat(tmp_path, Model({"reply": "One night with everyone, driving, up to $4,000 per person."})),
                 "all people invited. 11/27-11/29", first["draft_id"])
    assert third["ready"] and third["missing"] == []
    assert third["request"]["invitees"] == ["bob", "carol", "dave"]
    assert third["request"]["values"] == values
    assert request_problems(third["request"], DOMAINS, {"bob", "carol", "dave"}, NOW) == []


def test_corrections_preserve_unmentioned_facts_and_do_not_extend_an_exclusive_date_twice(tmp_path):
    model = Model({"domain": "weekend-trip", "title": "Ski trip", "invitees": ["bob"], "values": {
        "destinations": [{"value": "Whistler", "price": None}], "night_count": 1,
        "budget_cap_usd": 4000, "travel_modes": ["drive"]}, "reply": "Ready to review."})
    first = turn(chat(tmp_path, model), "Trip this weekend with Bob, Whistler, one night, drive, budget $4000 each")
    assert first["ready"]
    old = first["request"]["values"]
    second = turn(chat(tmp_path, Model({"values": {"budget_cap_usd": None, "earliest": old["earliest"], "latest": old["latest"]},
        "date_only": [], "reply": "Each trip costs $3,000."})),
        "actually 3k each", first["draft_id"])
    assert second["ready"]
    assert second["request"]["values"] == {**old, "budget_cap_usd": 3000}
    assert second["request"]["invitees"] == ["bob"]
    assert second["date_only"] == ["earliest", "latest"]
    assert "up to $3,000 per person" in second["reply"] and "Costs remain unknown" in second["reply"]


def test_wrong_domain_fields_are_refused_and_do_not_pollute_the_saved_draft(tmp_path):
    model = Model({"domain": "weekend-trip", "values": {"duration_minutes": 90}, "reply": "How many minutes?"},
                  {"domain": "weekend-trip", "values": {"night_count": 1}, "reply": "Who is coming?"})
    result = turn(chat(tmp_path, model), "Trip this weekend, one night")
    assert "duration_minutes" not in result["request"]["values"]
    assert result["request"]["values"]["night_count"] == 1
    assert len(model.calls) == 2
    error_messages = model.calls[1][0]
    assert any(m["role"] == "tool" and "Use only fields" in m["content"] for m in error_messages)


def test_actual_price_needs_an_owner_quote_and_an_omitted_optional_cap_stays_absent(tmp_path):
    model = Model({"domain": "dinner", "title": "Dinner", "invitees": ["bob"], "values": {
        "venues": [{"value": "Luna", "price": 35}], "duration_minutes": 60,
        "earliest": "2026-11-27T18:00:00+09:00", "latest": "2026-11-27T21:00:00+09:00", "budget_cap_usd": 0},
        "price_quotes": {"Luna": "Luna costs $35"}, "reply": "Ready to review."})
    result = turn(chat(tmp_path, model), "Dinner Friday with Bob. Luna costs $35, one hour, 6 to 9 pm")
    assert result["ready"]
    assert result["request"]["values"]["venues"] == [{"value": "Luna", "price": 35}]
    assert "budget_cap_usd" not in result["request"]["values"]
    assert result["request"]["values"]["earliest"] == "2026-11-27T18:00:00-08:00"
    assert result["date_only"] == []


def test_missing_fixed_fee_is_unknown_and_replies_are_never_sliced_mid_sentence(tmp_path):
    result = turn(chat(tmp_path, Model({"domain": "study-session", "title": "Stats", "invitees": ["bob"], "values": {
        "topic": "Statistics", "duration_minutes": 60}, "reply": "The draft is ready to review."})),
        "Statistics study session this weekend with Bob for one hour")
    assert result["ready"] and result["request"]["values"]["fee_per_person_usd"] is None
    text = "A complete sentence. " * 50
    assert plain(text) == text.strip()


def test_a_known_estimate_can_equal_the_cap_when_both_have_owner_context(tmp_path):
    result = turn(chat(tmp_path, Model({"domain": "dinner", "title": "Dinner", "invitees": ["bob"], "values": {
        "venues": [{"value": "Luna", "price": 35}], "duration_minutes": 60, "budget_cap_usd": 35},
        "price_quotes": {"Luna": "Luna costs $35 per person"}})),
        "Dinner this weekend with Bob for one hour. Luna costs $35 per person; my budget is $35.")
    assert result["ready"]
    assert result["request"]["values"]["budget_cap_usd"] == 35
    assert result["request"]["values"]["venues"] == [{"value": "Luna", "price": 35}]
    assert "Costs remain unknown" not in result["reply"]


def test_a_failed_correction_keeps_the_last_draft_but_blocks_review(tmp_path):
    first = turn(chat(tmp_path, Model({"domain": "dinner", "title": "Dinner", "invitees": ["bob"], "values": {
        "venues": [{"value": "Luna", "price": None}], "duration_minutes": 60}})),
        "Dinner this weekend with Bob at Luna for one hour")
    assert first["ready"]
    failed = turn(chat(tmp_path, Model()), "Actually only Saturday", first["draft_id"])
    assert failed["request"] == first["request"]
    assert not failed["ready"] and failed["missing"] == ["Request details"]
    assert "could not update" in failed["reply"]


def test_everyone_expansion_respects_exclusions_and_negation(tmp_path):
    first = turn(chat(tmp_path, Model({"domain": "dinner", "invitees": ["bob", "carol", "dave"]})),
                 "Dinner this weekend, everyone except Bob")
    assert first["request"]["invitees"] == ["carol", "dave"]
    other = tmp_path / "other"
    other.mkdir()
    second = turn(chat(other, Model({"domain": "dinner", "invitees": ["bob", "carol", "dave"]})),
                  "Dinner this weekend. Do not invite everyone; just Bob")
    assert second["request"]["invitees"] == ["bob"]
