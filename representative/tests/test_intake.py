import asyncio
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from representative.agent import intake as intake_module
from representative.agent.intake import Intake, relative_day, request_problems
from representative.agent.intake import _spending_cap
from representative.agent.owner_chat import plain
from representative.models.client import Completion, ToolCall
from schemas.requests import request_values_schema

ROOT = Path(__file__).resolve().parents[2]
DOMAINS = {p.stem: json.loads(p.read_text()) for p in (ROOT / "domains").glob("*.json")}
PROFILE = {"id": "alice", "name": "Alice", "timezone": "America/Los_Angeles"}
USERS = [{"id": p, "name": p.title()} for p in ("alice", "bob", "carol", "dave")]
NOW = datetime(2026, 11, 24, 18, 0, tzinfo=ZoneInfo(PROFILE["timezone"]))


@pytest.mark.parametrize("text,expected", [
    ("My budget is $1000. Cedar Lake costs $200 per person.", 1000),
    ("Luna costs $35 per person.", None), ("No budget cap; Cedar Lake costs $200 per person.", None),
    ("No budget cap, Cedar Lake costs $200 per person.", None),
    ("Keep it under $400 per person. Cedar Lake costs $200 each.", 400)])
def test_candidate_prices_cannot_become_spending_caps(text, expected):
    assert _spending_cap(text) == expected


class Model:
    def __init__(self, *patches):
        self.patches = list(patches)
        self.calls = []

    async def complete(self, messages, tools):
        self.calls.append((messages, tools))
        if tools[0]["function"]["name"] == "select_group_type":
            return Completion(content="", tool_calls=[ToolCall("type", "select_group_type", {"domain": self.patches[0]["domain"]})],
                              finish_reason="tool_calls", provider="test", model="test", usage={}, seconds=0)
        patch = self.patches.pop(0)
        patch = {k: v for k, v in patch.items() if k != "reply"}
        patch.setdefault("invitees", [])
        source = messages[-1]["content"]
        if messages[-1]["role"] != "user":
            source = next(m["content"] for m in reversed(messages) if m["role"] == "user")
        source = next((m["content"] for m in reversed(messages) if m["role"] == "user" and not m["content"].startswith("Call ")), source)
        fields = tools[0]["function"]["parameters"]["properties"]["values"]["properties"]
        values = patch.get("values") or {}
        patch["values"] = {name: {"quote": source if value is not None else "", "value": value}
                           for name, value in {**dict.fromkeys(fields), **values}.items()}
        return Completion(content="", tool_calls=[ToolCall("draft", "update_draft", patch)],
                          finish_reason="tool_calls", provider="test", model="test", usage={}, seconds=0)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(intake_module, "current_time", lambda zone: NOW.astimezone(zone))


def chat(tmp_path, model):
    return Intake(PROFILE, DOMAINS, model, tmp_path)


def turn(agent, text, draft=None):
    return asyncio.run(agent.reply(draft, text, USERS))


@pytest.mark.parametrize("text,expected", [
    ("next Wednesday evening", "2026-12-02"), ("next Thursday", "2026-11-26"),
    ("today", "2026-11-25"), ("tomorrow", "2026-11-26"), ("day after tomorrow", "2026-11-27"),
    ("next Wednesday, December 9", None), ("next Wednesday, 12/9", None),
    ("next Wednesday, 2026-12-09", None), ("next Wednesday through Friday", None),
    ("not today", None), ("avoid next Wednesday", None)])
def test_relative_day_uses_a_future_weekday_and_preserves_explicit_dates(text, expected):
    now = datetime(2026, 11, 25, 11, 0, tzinfo=ZoneInfo(PROFILE["timezone"]))
    result = relative_day(text, now)
    assert (result.isoformat() if result else None) == expected


def test_relative_weekday_uses_the_owners_current_local_date():
    instant = datetime.fromisoformat("2026-11-26T05:30:00+00:00")
    assert relative_day("next Thursday", instant.astimezone(ZoneInfo("America/Los_Angeles"))).isoformat() == "2026-11-26"
    assert relative_day("next Thursday", instant.astimezone(ZoneInfo("America/New_York"))).isoformat() == "2026-12-03"


def test_next_same_weekday_corrects_model_date_and_retains_clocks_across_corrections(tmp_path, monkeypatch):
    now = datetime(2026, 11, 25, 11, 0, tzinfo=ZoneInfo(PROFILE["timezone"]))
    monkeypatch.setattr(intake_module, "current_time", lambda zone: now.astimezone(zone))
    values = {"venues": [{"value": "Luna Trattoria", "price": 30}, {"value": "Cedar Cafe", "price": 25}],
              "earliest": "2026-11-25T18:00", "latest": "2026-11-25T20:00",
              "duration_minutes": 120, "budget_cap_usd": 40}
    model = Model({"domain": "dinner", "title": "Dinner with Bob and Carol", "invitees": ["bob", "carol"], "values": values},
                  {"values": {"earliest": "2026-12-03T18:00", "latest": "2026-12-03T20:00"}},
                  {"values": {"earliest": "2026-12-09T18:00", "latest": "2026-12-09T20:00"}})
    agent = chat(tmp_path, model)
    first = turn(agent, "Plan dinner with Bob and Carol next Wednesday evening, from 6 to 8. Luna Trattoria for $30 each or Cedar Cafe for $25 each, budget $40 per person.")
    assert first["ready"] and first["date_only"] == []
    assert first["request"]["values"]["earliest"] == "2026-12-02T18:00:00-08:00"
    assert first["request"]["values"]["latest"] == "2026-12-02T20:00:00-08:00"
    assert first["reply"].count("with Bob and Carol") == 1
    second = turn(agent, "Actually make it tomorrow instead, keeping the same time and places.", first["draft_id"])
    assert second["ready"] and second["request"]["values"]["earliest"] == "2026-11-26T18:00:00-08:00"
    assert second["request"]["values"]["latest"] == "2026-11-26T20:00:00-08:00"
    third = turn(agent, "Actually next Wednesday, December 9. Keep the times unchanged.", first["draft_id"])
    assert third["ready"] and third["request"]["values"]["earliest"] == "2026-12-09T18:00:00-08:00"
    assert third["request"]["values"]["venues"] == first["request"]["values"]["venues"]


def test_typed_values_schema_requires_canonical_choice_keys():
    import jsonschema

    schema = request_values_schema(DOMAINS["dinner"])
    jsonschema.validate({"venues": [{"value": "Luna", "price": 35}]}, schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"venues": [{"name": "Luna", "price": 35}]}, schema)


def test_direct_priced_choices_keep_owner_amounts_without_model_quote_metadata(tmp_path):
    model = Model({"domain": "dinner", "title": "Dinner", "invitees": ["bob"], "values": {
        "venues": [{"value": "Olive Garden", "price": 30}, {"value": "Luna Trattoria", "price": 35}],
        "earliest": "2026-12-04T18:00", "latest": "2026-12-04T21:00", "duration_minutes": 90,
        "budget_cap_usd": 40}})
    result = turn(chat(tmp_path, model), "Dinner with Bob on December 4, 6 to 9 pm. Olive Garden for $30 each or Luna Trattoria for $35 each, 90 minutes. Budget $40 each.")
    assert result["ready"] and result["request"]["values"]["venues"] == [
        {"value": "Olive Garden", "price": 30}, {"value": "Luna Trattoria", "price": 35}]
    assert result["request"]["values"]["budget_cap_usd"] == 40


def test_weekend_trip_description_does_not_override_explicit_calendar_dates(tmp_path):
    model = Model({"domain": "weekend-trip", "title": "Trip", "invitees": ["bob"], "values": {
        "destinations": [{"value": "Joshua Tree", "price": None}], "earliest": "2026-12-11",
        "latest": "2026-12-13", "night_count": 2, "travel_modes": ["drive"], "budget_cap_usd": 3000}})
    result = turn(chat(tmp_path, model), "Weekend trip with Bob December 11 to December 13, Joshua Tree, two nights, drive. Budget 3k each.")
    values = result["request"]["values"]
    assert result["ready"] and values["earliest"] == "2026-12-11T00:00:00-08:00"
    assert values["latest"] == "2026-12-14T00:00:00-08:00" and values["destinations"][0]["price"] is None


def test_date_only_metadata_cannot_widen_explicit_times_or_later_corrections(tmp_path):
    values = {"venues": [{"value": "Luna", "price": 35}], "earliest": "2026-12-04T18:00",
              "latest": "2026-12-04T21:00", "duration_minutes": 90, "budget_cap_usd": 40}
    first = turn(chat(tmp_path, Model({"domain": "dinner", "title": "Dinner", "invitees": ["bob"],
        "values": values, "date_only": ["earliest", "latest"]})),
        "Dinner with Bob December 4 between 6 and 9 pm, Luna for $35 each, 90 minutes, budget $40 each.")
    assert first["ready"] and first["date_only"] == []
    assert first["request"]["values"]["earliest"] == "2026-12-04T18:00:00-08:00"
    assert first["request"]["values"]["latest"] == "2026-12-04T21:00:00-08:00"
    assert "06:00 PM to 09:00 PM" in first["reply"]
    next_turn = turn(chat(tmp_path, Model({"values": {"earliest": "2026-12-04", "latest": "2026-12-04",
        "budget_cap_usd": 38}, "date_only": ["earliest", "latest"]})), "Actually budget $38 each", first["draft_id"])
    assert next_turn["ready"] and next_turn["date_only"] == []
    assert next_turn["request"]["values"]["earliest"] == first["request"]["values"]["earliest"]
    assert next_turn["request"]["values"]["latest"] == first["request"]["values"]["latest"]


def test_date_literal_for_an_explicit_clock_request_gets_a_corrective_tool_turn(tmp_path):
    base = {"domain": "dinner", "title": "Dinner", "invitees": ["bob"], "date_only": ["earliest", "latest"],
            "values": {"venues": [{"value": "Luna", "price": None}], "earliest": "2026-12-04",
                       "latest": "2026-12-04", "duration_minutes": 90}}
    model = Model(base, {**base, "date_only": [], "values": {**base["values"],
        "earliest": "2026-12-04T18:00", "latest": "2026-12-04T21:00"}})
    result = turn(chat(tmp_path, model), "Dinner with Bob December 4, Luna, 90 minutes, between 6 and 9 pm")
    assert result["ready"] and result["date_only"] == [] and len(model.calls) == 2
    assert "clock time" in json.dumps(model.calls[1][0])


def test_seeded_group_correction_retains_request_and_draft_after_restart(tmp_path):
    request = {"domain": "dinner", "title": "Dinner", "timezone": PROFILE["timezone"], "invitees": ["bob"],
               "details": "Catch up", "values": {"venues": [{"value": "Luna", "price": None}],
                   "earliest": "2026-11-27T18:00:00-08:00", "latest": "2026-11-27T21:00:00-08:00",
                   "duration_minutes": 60}}
    view = {"group": {"id": "dinner-1", "domain": "dinner", "request_revision": 2, "current_version": 3,
                      "request": {k: request[k] for k in ("title", "timezone", "values", "details")},
                      "members": [{"owner_id": "alice"}, {"owner_id": "bob"}]}}
    agent = chat(tmp_path, Model({"values": {"duration_minutes": 90}}))
    seed = agent.seed_group(view)
    assert seed["request"] == request and seed["ready"]
    result = turn(agent, "Make it 90 minutes", seed["draft_id"])
    assert result["request"]["values"]["duration_minutes"] == 90
    resumed = chat(tmp_path, Model()).seed_group(view)
    assert resumed["draft_id"] == seed["draft_id"] and resumed["request"] == result["request"]
    assert resumed["request_revision"] == 2 and resumed["proposal_version"] == 3
    assert view["group"]["request"]["values"]["duration_minutes"] == 60
    view["group"]["current_version"] = 4
    reviewed = chat(tmp_path, Model()).seed_group(view)
    assert reviewed["request"] == resumed["request"] and reviewed["proposal_version"] == 4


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
        "actually cap 3k each", first["draft_id"])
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
    assert any(m["role"] == "tool" and "Additional properties" in m["content"] for m in error_messages)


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
