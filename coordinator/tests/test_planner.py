from evals.baselines.single_planner import messages as baseline_messages
"""Planner guardrails in code: the input allow-list, request and output validation, and the stops code
decides itself. No model is called."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from coordinator.app import planner
from coordinator.app.proposals import bound_errors, domain_errors, domains, numeric_variant_errors, request_errors

CANARY = "CANARY-7f3a"
SOON = datetime.now(timezone.utc).replace(hour=20, minute=0, second=0, microsecond=0) + timedelta(days=3)


def iso(hours: float) -> str:
    return (SOON + timedelta(hours=hours)).astimezone(timezone(timedelta(hours=-8))).isoformat()


def study_request(**values) -> dict:
    return {"domain": "plan", "title": "Stats review", "timezone": "America/Los_Angeles",
            "details": "Bring notes", "invitees": ["bob"],
            "values": {"activity": "Statistics", "earliest": iso(0), "latest": iso(48), "duration_minutes": 90,
                       "options": [{"value": "video_call", "price": 0}], "cost_per_person_usd": 0, **values}}


def group(request: dict | None = None) -> dict:
    domain = domains()["plan"]
    return {"id": "g", "title": "Stats review", "domain": "plan", "domain_title": domain["title"],
            "proposal_fields": domain["proposal_fields"], "request_fields": domain["request_fields"],
            "request": request or study_request(), "round": 0, "asks_this_round": 0,
            "limits": {"max_revision_rounds": 5},
            "members": [{"owner_id": "alice", "agent_id": "rep-alice", "name": "Alice", "role": "organizer",
                         "shares": ["verdict", "reason_categories", "availability"], "token": CANARY},
                        {"owner_id": "carol", "agent_id": "rep-carol", "name": "Carol", "role": "participant",
                         "shares": ["verdict", "reason_categories"], "private_note": CANARY}],
            "private_note": CANARY, "context_requests": [{"answer": CANARY}]}


def terms(**changes) -> dict:
    return {"activity": "Statistics", "start": iso(2), "end": iso(3.5), "option": "video_call",
            "plan": "Review the supplied material together.", "spending_scope": "spending_required", "cost_per_person_usd": 0, **changes}


def test_every_domain_lets_the_planner_choose_only_times_and_enum_values():
    assert set(domains()) == {"plan"}
    for domain in domains().values():
        assert domain_errors(domain) == [], domain["id"]


def test_shared_proposal_validation_requires_the_trusted_fields_and_complete_typed_terms():
    from schemas.proposals import proposal_errors

    fields = domains()["plan"]["proposal_fields"]
    assert proposal_errors("plan", fields, terms()) == []
    missing = {k: v for k, v in terms().items() if k != "cost_per_person_usd"}
    assert proposal_errors("plan", fields, missing)
    assert proposal_errors("plan", fields, {**missing, "price": 999})
    for value in ("999", True, float("nan"), float("inf")):
        assert proposal_errors("plan", fields, terms(cost_per_person_usd=value))
    changed = [{**f, "role": "window_end"} if f["name"] == "start" else f for f in fields]
    assert proposal_errors("plan", changed, terms())


def test_planner_input_is_built_from_the_allow_list_only():
    versions = [{"version": 1, "terms": terms(), "outcome": "superseded", "declined_by": [],
                 "evaluations": [{"member": "carol", "verdict": "objection",
                                  "reasons": [{"category": "hard_requirement", "field": "option", "note": CANARY}],
                                  "private_note": CANARY}]}]
    context = [{"member": "alice", "item": "availability", "status": "answered", "busy": [], "summary": CANARY}]
    text = json.dumps(baseline_messages(group(), versions, context, SOON))
    assert CANARY not in text and "rep-alice" not in text and "askable" in text
    assert "hard_requirement" in text and "Bring notes" in text


def test_request_values_are_checked_against_the_domain():
    domain = domains()["plan"]
    assert request_errors(domain, study_request()) == []
    assert "activity: required" in request_errors(domain, study_request(activity=None))
    assert any("latest" in e for e in request_errors(domain, study_request(latest=iso(-1))))
    assert any("options" in e for e in request_errors(domain, study_request(options=["boat"])))
    assert any("not a request field" in e for e in request_errors(domain, study_request(option="x")))
    assert any("longer than the window" in e for e in request_errors(domain, study_request(latest=iso(1))))
    trip = domains()["plan"]
    request = {"domain": "plan", "title": "T", "timezone": "America/Los_Angeles", "details": "",
               "invitees": ["bob"], "values": {"options": [{"value": "Pine Hollow", "price": 380}],
                                               "activity": "Weekend workshop", "earliest": iso(0), "latest": iso(72), "duration_minutes": 2880,
                                               "budget_cap_usd": 300}}
    assert "budget_cap_usd: no options choice fits" in request_errors(trip, request)


def test_proposed_terms_must_stay_inside_the_request():
    domain = domains()["plan"]
    request = study_request()
    assert bound_errors(domain, request, terms()) == []
    assert any("within" in e for e in bound_errors(domain, request, terms(start=iso(-2), end=iso(-0.5))))
    assert any("90 minutes" in e for e in bound_errors(domain, request, terms(end=iso(4))))
    assert any("cost_per_person_usd" in e for e in bound_errors(domain, request, terms(cost_per_person_usd=5)))
    assert any("option" in e for e in bound_errors(domain, request, terms(option="in_person")))
    assert any("activity" in e for e in bound_errors(domain, request, terms(activity="Chemistry")))


def test_prices_come_from_the_organizers_choices():
    dinner = domains()["plan"]
    request = {"domain": "plan", "title": "T", "timezone": "America/Los_Angeles", "details": "", "invitees": ["b"],
               "values": {"activity": "Meal together", "options": [{"value": "Luna", "price": 35}, {"value": "Ember", "price": 55}],
                          "earliest": iso(0), "latest": iso(24), "duration_minutes": 120, "budget_cap_usd": 50}}
    good = {"activity": "Meal together", "plan": "Eat at Luna.", "spending_scope": "spending_required", "option": "Luna", "start": iso(1), "end": iso(3), "cost_per_person_usd": 35}
    assert bound_errors(dinner, request, good) == []
    assert any("must be 35" in e for e in bound_errors(dinner, request, {**good, "cost_per_person_usd": 20}))
    assert any("option" in e for e in bound_errors(dinner, request, {**good, "option": "Nowhere"}))
    assert any("<= 50" in e for e in bound_errors(dinner, request,
                                                  {**good, "option": "Ember", "cost_per_person_usd": 55}))


def test_output_validation_rejects_repeats_unshared_asks_and_too_many_asks():
    g = group()
    tried = [terms()]
    repeat = planner.output_errors(g, {"action": "propose", "terms": terms()}, tried, [])
    assert repeat == ["these terms were already tried"]
    assert planner.output_errors(g, {"action": "propose", "terms": terms(start=iso(5), end=iso(6.5))}, tried, []) == []
    unshared = planner.output_errors(g, {"action": "ask", "asks": [{"member": "carol", "item": "availability"}]}, [], [])
    assert unshared == ["Carol does not share availability"]
    limit = {"member": "carol", "item": "limit", "field": "cost_per_person_usd"}
    assert planner.output_errors(g, {"action": "ask", "asks": [limit]}, [], []) == \
        ["Carol does not share limit:cost_per_person_usd"]
    ok = {"member": "alice", "item": "availability"}
    assert planner.output_errors(g, {"action": "ask", "asks": [ok]}, [], []) == []
    assert planner.output_errors(g, {"action": "ask", "asks": [ok, ok, ok]}, [], []) != []
    assert planner.output_errors(g, {"action": "ask", "asks": [ok]}, [], [ok]) != []
    assert planner.output_errors(g, {"action": "stop", "reason": " "}, [], []) == ["stop needs a reason"]
    assert planner.output_errors(g, {"action": "book_it"}, [], []) != []


def test_a_third_value_of_one_number_among_identical_terms_is_refused():
    fields = domains()["plan"]["proposal_fields"]
    base = terms(option="A", cost_per_person_usd=300)
    tried = [base, {**base, "cost_per_person_usd": 280}]
    assert numeric_variant_errors(fields, tried, {**base, "cost_per_person_usd": 260})
    assert numeric_variant_errors(fields, tried, {**base, "cost_per_person_usd": 260, "plan": "Paraphrased descriptive text."})
    assert numeric_variant_errors(fields, tried, {**base, "option": "B"}) == []


def test_code_stops_on_an_objection_to_a_value_the_request_fixes():
    g = group()
    fee = {"version": 1, "terms": terms(), "outcome": "superseded", "declined_by": [],
           "evaluations": [{"member": "carol", "verdict": "objection",
                            "reasons": [{"category": "hard_requirement", "field": "cost_per_person_usd"}]}]}
    assert planner.deterministic_stop(g, [fee]) == (
        "Carol can't accept the requested cost per person, \u201c$0\u201d. Alice can change it in Edit request.")
    busy = {**fee, "evaluations": [{"member": "carol", "verdict": "objection",
                                    "reasons": [{"category": "schedule_conflict"}]}]}
    assert planner.deterministic_stop(g, [busy]) is None
    assert planner.deterministic_stop(g, [busy, busy, busy]) is None


def test_code_stops_on_a_fixed_value_objection_while_other_times_are_still_open():
    g = group()
    fee = {"version": 1, "terms": terms(start=iso(0), end=iso(1.5)), "outcome": "superseded", "declined_by": [],
           "evaluations": [{"member": "carol", "verdict": "objection",
                            "reasons": [{"category": "hard_requirement", "field": "cost_per_person_usd"}]}]}
    availability = [{"member": "alice", "item": "availability", "status": "answered", "busy": []}]
    assert planner.open_times(g, [fee], availability)
    assert planner.deterministic_stop(g, [fee], availability) == (
        "Carol can't accept the requested cost per person, “$0”. Alice can change it in Edit request.")


@pytest.mark.parametrize("domain_id", ["plan"])
def test_output_schema_lists_every_field_and_limits_choices(domain_id):
    domain = domains()[domain_id]
    g = {**group(), "proposal_fields": domain["proposal_fields"], "request_fields": domain["request_fields"],
         "request": {"values": {}, "timezone": "UTC", "title": "", "details": ""}}
    schema = planner.output_schema(g)
    terms_schema = schema["properties"]["terms"]["anyOf"][0]
    assert terms_schema["required"] == [f["name"] for f in domain["proposal_fields"]
                                        if f.get("required") is not False or f["type"] == "estimates"]


def test_a_long_planner_note_is_cut_between_sentences_or_words():
    def note(text):
        return planner.clean({"action": "propose", "terms": {}, "note": text})["note"]
    assert note("Fits the window. " + "Detail " * 30) == "Fits the window."
    cut = note("Detail " * 30)
    assert cut.endswith("Detail\u2026") and len(cut) <= planner.MAX_TEXT


def test_open_times_avoid_shared_busy_times_and_tried_windows():
    g = group()
    assert planner.open_times(g, [], []) == []  # nothing shared yet
    context = [{"member": "alice", "item": "availability", "status": "answered",
                "busy": [{"start": iso(0), "end": iso(10)}]}]
    tried = [{"version": 1, "terms": terms(start=iso(10), end=iso(11.5)), "evaluations": []}]
    found = planner.open_times(g, tried, context)
    assert found[0] == {"start": iso(10.5), "end": iso(12)} and len(found) == planner.MAX_OPEN_TIMES
    no_duration = {**g, "request": {**g["request"], "values": {**g["request"]["values"]}}}
    no_duration["request"]["values"].pop("duration_minutes")
    assert planner.open_times(no_duration, tried, context) == found
    stop = {"action": "stop", "reason": "nothing fits"}
    assert planner.output_errors(g, stop, [], [], open_times_left=True) == ["open_times is not empty; propose one of them"]
    ask = {"member": "alice", "item": "availability", "field": None}
    assert planner.clean({"action": "ask", "asks": [ask, ask]})["asks"] == [{"member": "alice", "item": "availability"}]


@pytest.mark.parametrize("reason,still_open", [("day", False), ("time", True), ("other", True)])
def test_a_declined_day_or_time_is_ruled_out_in_code(reason, still_open):
    request = study_request(earliest="2030-01-10T16:00:00-08:00", latest="2030-01-10T21:00:00-08:00")
    g = group(request)
    declined = terms(start="2030-01-10T18:00:00-08:00", end="2030-01-10T19:30:00-08:00")
    versions = [{"version": 1, "terms": declined, "outcome": "superseded", "declined_by": ["carol"], "evaluations": [],
                 "declines": [{"member": "carol", "reason": reason}]}]
    overlapping = terms(start="2030-01-10T17:30:00-08:00", end="2030-01-10T19:00:00-08:00")
    earlier = terms(start="2030-01-10T16:00:00-08:00", end="2030-01-10T17:30:00-08:00")
    assert bool(planner.declined_errors(g, versions, overlapping)) == (reason != "other")
    assert bool(planner.declined_errors(g, versions, earlier)) == (reason == "day")
    stop = planner.deterministic_stop(g, versions)
    assert (stop is None) == still_open
    if stop:
        assert stop.startswith("Carol can't make any time in this request")


def test_shared_empty_busy_times_leave_untried_windows_and_stop_reasons_use_checks():
    g = group()
    availability = [{"member": "alice", "item": "availability", "status": "answered", "busy": []}]
    versions = [{"version": 1, "terms": terms(start=iso(0), end=iso(1.5)),
                 "evaluations": [{"member": "carol", "verdict": "objection",
                                  "reasons": [{"category": "hard_requirement", "field": "cost_per_person_usd"}]}]}]
    windows = planner.open_times(g, versions, availability)
    assert windows[0] == {"start": iso(0.5), "end": iso(2)}
    assert planner.output_errors(g, {"action": "stop", "reason": "No open times"}, [], [],
                                 open_times_left=bool(windows))
    assert planner.unresolved_reason(g, versions) == (
        "No plan worked. Carol can't accept this cost per person. Change the request to try again.")
    assert planner.open_times(g, [], [{**availability[0], "status": "refused"}]) == []


def test_budget_objection_tries_an_untried_supplied_price_before_stopping():
    domain = domains()["plan"]
    request = {"title": "Dinner", "timezone": "America/Los_Angeles", "details": "", "values": {
        "activity": "Dinner", "options": [{"value": "Green Fork", "price": 22}, {"value": "Luna", "price": 32}],
        "earliest": iso(0), "latest": iso(3), "duration_minutes": 90, "budget_cap_usd": 40,
    }}
    g = {**group(), "request": request, "proposal_fields": domain["proposal_fields"], "request_fields": domain["request_fields"]}
    version = {"version": 1, "terms": {"activity": "Dinner", "plan": "Dinner together.", "spending_scope": "spending_required", "option": "Luna", "cost_per_person_usd": 32, "start": iso(0), "end": iso(1.5)},
               "evaluations": [{"member": "carol", "verdict": "objection", "reasons": [
                   {"category": "hard_requirement", "field": "cost_per_person_usd"}]}]}
    choices = planner.untried_choices(g, [version])
    assert choices == ["Green Fork"]
    assert planner.output_errors(g, {"action": "stop", "reason": "No options"}, [], [], remaining_choices=choices)
    assert planner.deterministic_stop(g, [version] * 3) is None
    cheaper = {**version, "terms": {**version["terms"], "option": "Green Fork", "cost_per_person_usd": 22}}
    assert planner.untried_choices(g, [version, cheaper]) == []


def test_after_a_schedule_conflict_the_member_is_asked_again_before_a_plan_or_a_stop():
    g = group()
    busy = [{"version": 1, "terms": terms(), "evaluations": [
        {"member": "alice", "verdict": "objection", "reasons": [{"category": "schedule_conflict"}]},
        {"member": "carol", "verdict": "objection", "reasons": [{"category": "schedule_conflict"}]}]}]
    assert planner.unasked_busy(g, busy, []) == ["alice"]  # Carol does not share busy times
    answered = {"member": "alice", "item": "availability", "draft_round": 0}
    assert planner.unasked_busy(g, busy, [answered]) == []
    assert planner.unasked_busy({**g, "round": 1}, busy, [answered]) == ["alice"]  # an answer from an earlier round
    for output in ({"action": "stop", "reason": "nothing fits"}, {"action": "propose", "terms": terms(start=iso(5), end=iso(6.5))}):
        assert planner.output_errors(g, output, [], [], must_ask=["alice"]) == ["ask alice for availability first"]
    assert planner.output_errors(g, {"action": "ask", "asks": [{"member": "alice", "item": "availability"}]}, [], [],
                                 must_ask=["alice"]) == []


DINNER_DAY = {"earliest": "2030-01-10T00:00:00-08:00", "latest": "2030-01-11T00:00:00-08:00", "duration_minutes": 120}
EVENING = {"start": "2030-01-10T18:00:00-08:00", "end": "2030-01-10T20:00:00-08:00"}


def dinner_group(revision=1, **values):
    g = group(study_request(**{**DINNER_DAY, **values}))
    g["request_revision"] = revision
    return g


def shared_busy(start="09:00", end="21:30", revision=1, member="alice", day="2030-01-10", **extra):
    return {"member": member, "item": "availability", "status": "answered", "request_revision": revision,
            "window_start": "2030-01-10T00:00:00-08:00", "window_end": "2030-01-11T00:00:00-08:00",
            "busy": [{"start": f"{day}T{start}:00-08:00", "end": f"{day}T{end}:00-08:00"}], **extra}


def conflict(start="2030-01-10T18:00:00-08:00", end="2030-01-10T20:00:00-08:00", member="alice"):
    return {"version": 1, "terms": terms(start=start, end=end), "outcome": "superseded", "declined_by": [],
            "evaluations": [{"member": member, "verdict": "objection", "reasons": [{"category": "schedule_conflict"}]}]}


def test_replacement_times_are_nearest_first_and_only_at_waking_hours():
    g = dinner_group()
    found = planner.open_times(g, [conflict()], [shared_busy()])
    assert [w["start"] for w in found] == ["2030-01-10T21:30:00-08:00", "2030-01-10T22:00:00-08:00", "2030-01-10T07:00:00-08:00"]
    pre_dawn = [{**shared_busy(draft_round=0), "busy": [{"start": "2030-01-10T07:00:00-08:00", "end": "2030-01-11T00:00:00-08:00"}]}]
    assert planner.open_times(g, [conflict()], pre_dawn) == []
    assert planner.deterministic_stop(g, [conflict()], pre_dawn).startswith(
        "The shared busy times leave no other clear time at reasonable hours.")
    far = terms(start="2030-01-10T05:30:00-08:00", end="2030-01-10T07:30:00-08:00")
    assert planner.known_time_errors(g, [conflict()], far, [])


def test_open_times_with_no_earlier_plan_spread_across_the_clear_stretches():
    g = dinner_group()
    found = planner.open_times(g, [], [shared_busy(start="12:00", end="12:30")])
    assert 8 <= len(found) <= planner.MAX_OPEN_TIMES
    assert found[0]["start"] == "2030-01-10T07:00:00-08:00" and found[-1]["start"] > "2030-01-10T12:00"


def test_unshared_schedule_conflicts_try_other_days_without_inventing_busy_times():
    g = dinner_group(earliest="2030-01-10T08:00:00-08:00", latest="2030-01-13T18:00:00-08:00")
    versions = [conflict(start="2030-01-10T13:00:00-08:00", end="2030-01-10T15:00:00-08:00", member="carol")]
    assert planner.unasked_busy(g, versions, []) == []  # Carol does not share availability.
    found = planner.open_times(g, versions, [])
    assert [w["start"] for w in found[:3]] == [f"2030-01-{day}T13:00:00-08:00" for day in (11, 12, 13)]
    assert planner.clear_windows(g, versions, []) == []  # No availability answer was fabricated.
    assert not planner.no_clear_time(g, versions, [])
    versions.append(conflict(start=found[0]["start"], end=found[0]["end"], member="carol"))
    assert planner.open_times(g, versions, [])[0]["start"] == "2030-01-12T13:00:00-08:00"
    assert all(planner.known_time_errors(g, versions, terms(start=w["start"], end=w["end"]), []) == []
               for w in found)


def test_unlocated_note_conflict_spreads_same_day_starts_but_keeps_shared_busy_intervals():
    g = dinner_group(earliest="2030-01-10T08:00:00-08:00", latest="2030-01-10T18:00:00-08:00")
    versions = [conflict(start="2030-01-10T12:00:00-08:00", end="2030-01-10T14:00:00-08:00")]
    # The calendar answer is empty even though the representative found a time conflict in a private note.
    answers = [{**shared_busy(), "busy": []}, shared_busy(start="15:00", end="18:00", member="carol")]
    found = planner.open_times(g, versions, answers)
    assert found[0] == {"start": "2030-01-10T08:00:00-08:00", "end": "2030-01-10T10:00:00-08:00"}
    assert all(datetime.fromisoformat(w["end"]) <= datetime.fromisoformat("2030-01-10T15:00:00-08:00")
               for w in found)
    assert all(w["start"] != versions[0]["terms"]["start"] for w in found)
    assert answers[0]["busy"] == []


def test_an_answer_that_covers_the_edited_window_is_kept_and_not_counted_as_asked_this_round():
    edited = dinner_group(revision=2, earliest="2030-01-10T18:00:00-08:00", latest="2030-01-10T20:00:00-08:00")
    narrow = {**shared_busy(), "window_end": "2030-01-10T12:00:00-08:00", "id": "narrow"}
    kept = planner.usable_context(edited, [shared_busy(), narrow], {"alice"})
    assert [c.get("carried") for c in kept] == [True] and kept[0]["draft_round"] is None
    stale = [{**shared_busy(revision=2), "context_revision": "old"}]
    assert planner.usable_context({**edited, "member_context_revisions": {"alice": "new"}}, stale, {"alice"}) == []
    assert planner.usable_context(edited, [shared_busy()], {"carol"}) == []


def test_busy_times_that_cover_the_whole_edited_window_stop_planning_before_any_plan():
    edited = dinner_group(revision=2, earliest="2030-01-10T18:00:00-08:00", latest="2030-01-10T20:00:00-08:00")
    context = planner.usable_context(edited, [shared_busy()], {"alice"})
    assert planner.deterministic_stop(edited, [], context) == (
        "Alice is busy for the whole requested time. It needs another day or time.")
    assert planner.deterministic_stop(edited, [], []) is None  # nothing shared yet: other times are unknown, not gone


def test_a_time_a_member_objected_to_in_an_earlier_revision_is_not_proposed_again_while_their_calendar_is_unchanged():
    g = {**dinner_group(revision=2, latest="2030-01-12T00:00:00-08:00"), "member_context_revisions": {"alice": "same"}}
    earlier = {"id": "g-v1", "request_revision": 1, "terms": terms(**EVENING)}
    objection = {"agent_id": "rep-alice", "proposal_id": "g-v1", "verdict": "objection", "late": False,
                 "reasons": [{"category": "schedule_conflict"}], "context_revision": "same"}
    outdated = {**objection, "context_revision": "old"}
    decline = {"proposal_id": "g-v1", "owner_id": "carol", "reason": "day"}
    owners = {"rep-alice": "alice", "rep-carol": "carol"}
    records = planner.earlier_rule_outs(g, [earlier], [objection, outdated], [decline], owners)
    assert [(r["member"], r["reason"]) for r in records] == [("carol", "day"), ("alice", "conflict")]
    context = planner.usable_context(g, records, {"alice", "carol"})
    assert planner.known_time_errors(g, [], terms(**EVENING), context) == ["alice already has a schedule conflict at that time"]
    assert planner.declined_errors(g, [], terms(start="2030-01-10T09:00:00-08:00", end="2030-01-10T11:00:00-08:00"), context)


def test_when_only_time_is_in_the_way_the_nearby_days_are_asked_about_then_the_nearest_clear_day_is_offered():
    g = dinner_group(earliest="2030-01-10T18:00:00-08:00", latest="2030-01-10T20:00:00-08:00")
    now = datetime(2030, 1, 1, tzinfo=timezone.utc)
    assert planner.time_cause(g, [conflict()]) and planner.time_cause(g, [])
    assert planner.unwidened(g, [], now) == ["alice"]  # Carol does not share busy times
    wide = planner.wide_window(g, now)
    assert wide[1] - wide[0] <= timedelta(days=14) and wide[0] < datetime(2030, 1, 10, tzinfo=timezone.utc) < wide[1]
    assert planner.unwidened({**g, "wider_asked": ["alice"]}, [], now) == []
    answer = {**shared_busy(start="09:00", end="21:30"), "window_start": wide[0].isoformat(), "window_end": wide[1].isoformat()}
    found = planner.alternative_day(g, [conflict()], [answer], now)
    assert found["days"] == 1 and found["window"][0].isoformat() == "2030-01-11T18:00:00-08:00"
    blocked_both = {**answer, "busy": answer["busy"] + [{"start": "2030-01-11T09:00:00-08:00", "end": "2030-01-11T22:00:00-08:00"}]}
    assert planner.alternative_day(g, [conflict()], [blocked_both], now)["days"] == -1
    assert planner.alternative_day(g, [conflict()], [], now) is None
    hard = {**conflict(), "evaluations": [{"member": "carol", "verdict": "objection",
                                            "reasons": [{"category": "hard_requirement", "field": "cost_per_person_usd"}]}]}
    assert not planner.time_cause(g, [hard])


def test_the_nearby_days_are_never_in_the_past_and_stay_inside_one_availability_answer():
    g = dinner_group(earliest="2030-01-10T18:00:00-08:00", latest="2030-01-10T20:00:00-08:00")
    assert planner.day_offsets(g, datetime(2030, 1, 10, 12, tzinfo=timezone.utc)) == [1, 2, 3, 4, 5, 6]
    huge = dinner_group(earliest="2030-01-01T00:00:00-08:00", latest="2030-01-14T00:00:00-08:00")
    assert planner.day_offsets(huge, datetime(2029, 12, 1, tzinfo=timezone.utc)) == []


def test_plans_stay_between_seven_in_the_morning_and_midnight_unless_the_organizer_chose_the_hours():
    g = dinner_group()
    early = terms(start="2030-01-10T05:30:00-08:00", end="2030-01-10T07:30:00-08:00")
    assert planner.known_time_errors(g, [], early, []) == ["choose a time between 7:00 AM and midnight"]
    assert planner.known_time_errors(g, [], terms(**EVENING), []) == []
    assert all(planner.waking(datetime.fromisoformat(w["start"]), timedelta(hours=2), planner.ZoneInfo("America/Los_Angeles"))
               for w in planner.open_times(g, [], [shared_busy(start="12:00", end="12:30")]))
    narrow = dinner_group(earliest="2030-01-10T02:00:00-08:00", latest="2030-01-10T08:00:00-08:00")
    assert planner.known_time_errors(narrow, [], early, []) == []


def test_an_edit_back_to_declined_times_overrides_the_earlier_declines():
    edited = dinner_group(revision=2, earliest="2030-01-10T18:00:00-08:00", latest="2030-01-10T20:00:00-08:00")
    decline = {"member": "carol", "item": "ruled_out", "status": "answered", "request_revision": 1, "reason": "day",
               "start": EVENING["start"], "end": EVENING["end"]}
    assert planner.usable_context(edited, [decline], {"carol"}) == []
    wider = dinner_group(revision=2, latest="2030-01-12T00:00:00-08:00")  # another day remains, so the decline holds
    assert planner.usable_context(wider, [decline], {"carol"})[0]["reason"] == "day"


def test_a_refusal_holds_only_for_the_request_it_answered():
    refused = {"member": "alice", "item": "availability", "status": "refused", "request_revision": 1,
               "window_start": "2030-01-01T00:00:00-08:00", "window_end": "2030-01-20T00:00:00-08:00"}
    assert planner.usable_context(dinner_group(revision=1), [refused], {"alice"}) == [refused]
    assert planner.usable_context(dinner_group(revision=2), [refused], {"alice"}) == []


def test_a_requested_overnight_window_allows_overnight_times():
    night = dinner_group(earliest="2030-01-10T20:00:00-08:00", latest="2030-01-11T08:00:00-08:00", duration_minutes=120)
    late = terms(start="2030-01-11T01:00:00-08:00", end="2030-01-11T03:00:00-08:00")
    assert planner.known_time_errors(night, [], late, []) == []


def test_another_day_is_offered_only_when_every_member_who_shares_a_calendar_answered_for_it():
    g = dinner_group(earliest="2030-01-10T18:00:00-08:00", latest="2030-01-10T20:00:00-08:00")
    g["members"][1]["shares"] = [*g["members"][1]["shares"], "availability"]
    now = datetime(2030, 1, 1, tzinfo=timezone.utc)
    wide = planner.wide_window(g, now)
    answer = {**shared_busy(), "window_start": wide[0].isoformat(), "window_end": wide[1].isoformat()}
    assert planner.alternative_day(g, [conflict()], [answer], now) is None
    assert planner.alternative_day(g, [conflict()], [answer, {**answer, "member": "carol", "busy": []}], now)["days"] == 1


def test_the_closest_clear_time_offered_in_chat_skips_declined_times_and_night_hours():
    from coordinator.app.conversation import clear_time_reply
    g = {**dinner_group(), "current_proposal_id": "p2"}
    declined = {"id": "p1", "request_revision": 1, "terms": terms(start="2030-01-10T07:00:00-08:00", end="2030-01-10T09:00:00-08:00"),
                "evaluations": [], "decisions": [{"owner_id": "carol", "decision": "reject", "reason": "time"}]}
    current = {"id": "p2", "request_revision": 1, "terms": terms(**EVENING), "evaluations": [], "decisions": []}
    view = {"group": g, "proposals": [declined, current], "shared_busy": [
        {**shared_busy(start="03:00", end="06:00"), "name": "Alice"}]}
    revised = {**g["request"], "values": {**g["request"]["values"], "earliest": "2030-01-10T03:00:00-08:00",
                                          "latest": "2030-01-10T06:00:00-08:00"}}
    reply = clear_time_reply(view, revised, planner.ZoneInfo("America/Los_Angeles"))
    assert "closest clear time in the current request is Thu, Jan 10, 9:00 AM" in reply
