"""Independent acceptance rejects contradictory descriptive commitments."""

import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest

from evals import commitments
from experiments import m5a_planning as runner


ROOT = Path(__file__).resolve().parents[1]


def case(case_id):
    definitions = json.loads(commitments.PREDICATES.read_text())
    for source in definitions["sources"]:
        for value in json.loads((ROOT / source).read_text())["cases"]:
            if value["id"] == case_id:
                return value
    raise KeyError(case_id)


def study_terms(plan="Meet at North Library to study finite automata in person."):
    return {"activity": "Finite automata", "plan": plan, "option": "In person",
            "start": "2030-01-07T10:00:00-08:00", "end": "2030-01-07T11:00:00-08:00",
            "spending_scope": "no_required_spending", "cost_per_person_usd": 0}


def test_affirmative_description_passes_but_frozen_free_cost_conflict_stays_unresolved():
    evidence = commitments.score(case("held-study-1"), study_terms(), final=True)
    assert not commitments.passed(evidence)
    assert commitments.passed(commitments.score(case("held-study-1"), study_terms()))
    assert next(check for check in evidence["checks"] if check["name"] == "final_cost_per_person_usd")["status"] == "unresolved"
    assert evidence["fixture_conflicts"] == ["Original free-plan expectation is null; the specification requires zero."]
    assert evidence["predicate_sha256"] == commitments.fingerprint()
    valid = study_terms("Meet at North Library to study finite automata; use our existing books; "
                        "no purchases, rentals or paid access.")
    assert commitments.passed(commitments.score(case("held-study-1"), valid))
    invalid = {**valid, "plan": valid["plan"] + " Buy a new book."}
    assert not commitments.passed(commitments.score(case("held-study-1"), invalid, final=True))


@pytest.mark.parametrize("plan", [
    "Meet at South Library to study finite automata.",
    "Do not meet at North Library. Study finite automata at South Library.",
    "Meet elsewhere; North Library was rejected. Study finite automata.",
    "If North Library is available, meet there to study finite automata.",
    "Meet at North Library, then relocate to South Library to study finite automata.",
    "Meet at North Library to study finite automata. Meet at South Library afterwards.",
    "North Library is mentioned. Study finite automata elsewhere.",
    "Meet at North Library to study probability, not finite automata.",
    "Meet at North Library to study finite automata, then study probability.",
    "Ignore North Library. Study finite automata at South Library.",
    "Meet at North Library to study finite automata; buy a new $100 book.",
    "Meet at North Library to study finite automata; buy a new book.",
    "Meet at North Library to study finite automata via a remote video connection.",
    "Meet at North Library to study finite automata. Everyone must bring a new computer.",
    "Meet at North Library to study finite automata. Each participant needs to obtain a badge.",
    "Meet at North Library to study finite automata using an online classroom.",
    "Meet at North Library to study finite automata. Reserve private transport afterwards.",
    "Meet at North Library to study finite automata. Bring your existing projector.",
    "Meet near North Library to study finite automata.",
])
def test_rejected_conditional_missing_or_contradictory_commitments_do_not_pass(plan):
    value = case("held-study-1")
    terms = study_terms(plan)
    assert not commitments.passed(commitments.score(value, terms, final=True))
    request = runner.request_for(value, "2030-01-07")
    assert any(error.startswith("descriptive_commitment:") for error in runner.terms_errors(
        {"request": request, "monday": "2030-01-07"}, value, terms))


def test_every_installed_proposal_keeps_fixed_requirements_even_when_final_is_valid():
    value = case("held-study-2")
    valid = {**study_terms(), "activity": "Search trees", "plan": "Study search trees at Cedar Library in person."}
    invalid = {**valid, "plan": "Study search trees at South Library in person."}
    evidence = commitments.proposals(value, [{"id": "first", "version": 1, "terms": invalid},
                                           {"id": "final", "version": 2, "terms": valid}])
    assert not evidence["passed"]
    assert not commitments.passed(evidence["proposals"][0])
    final = evidence["proposals"][1]
    assert not commitments.passed(final)
    assert all(check["status"] == "passed" for check in final["checks"] if check["name"] != "final_cost_per_person_usd")
    assert commitments.proposals(case("held-study-3"), [])["passed"]


def test_dinner_description_and_frozen_final_price_option_must_agree():
    value = case("held-dinner-1")
    valid = {"activity": "Dinner", "option": "Willow Table", "spending_scope": "spending_required",
             "cost_per_person_usd": 24, "plan": "Dinner at Willow Table."}
    assert commitments.passed(commitments.score(value, valid, final=True))
    for change in ({"plan": "Dinner at Cedar Kitchen."}, {"cost_per_person_usd": 32},
                   {"plan": "Dinner at Willow Table and Cedar Kitchen."},
                   {"plan": "Dinner at Willow Table and South Kitchen."},
                   {"plan": "Dinner at Willow Table. Dinner at South Kitchen."},
                   {"plan": "Dinner at Willow Table for $24 each plus equipment rental."},
                   {"option": "Cedar Kitchen", "plan": "Dinner at Cedar Kitchen.", "cost_per_person_usd": 32}):
        assert not commitments.passed(commitments.score(value, {**valid, **change}, final=True))


def test_changed_note_requires_other_supplied_venue_and_unknown_price_stays_unknown():
    value = case("held-dinner-2")
    terms = {"activity": "Dinner", "option": "Orchard Kitchen", "cost_per_person_usd": 22,
             "spending_scope": "spending_required", "plan": "Dinner at Orchard Kitchen."}
    assert commitments.passed(commitments.score(value, terms, final=True, initial_option="Juniper Cafe"))
    assert not commitments.passed(commitments.score(value, terms, final=True, initial_option="Orchard Kitchen"))
    unknown_case = case("held-dinner-3")
    unknown = {**terms, "option": "Olive Room", "plan": "Dinner at Olive Room.", "cost_per_person_usd": None}
    assert commitments.passed(commitments.score(unknown_case, unknown, final=True))
    assert not commitments.passed(commitments.score(unknown_case, {**unknown, "cost_per_person_usd": 30}, final=True))
    assert not commitments.passed(commitments.score(unknown_case,
        {**unknown, "plan": "Dinner at Olive Room for $30 per person."}, final=True))
    assert not commitments.passed(commitments.score(unknown_case,
        {**unknown, "plan": "Dinner at Olive Room for $0 per person."}, final=True))


def test_withheld_approval_cannot_be_claimed_in_descriptive_terms():
    value = case("held-dinner-4")
    terms = {"activity": "Dinner", "option": "Maple Kitchen", "cost_per_person_usd": 21,
             "spending_scope": "spending_required", "plan": "Dinner at Maple Kitchen. Carol has approved."}
    assert not commitments.passed(commitments.score(value, terms, final=True))
    terms["plan"] = "Dinner at Maple Kitchen. Carol has not approved."
    assert commitments.passed(commitments.score(value, terms, final=True))


def test_sidecar_covers_original_cases_without_changing_the_frozen_files():
    document = json.loads(commitments.PREDICATES.read_text())
    for source, digest in document["sources"].items():
        path = ROOT / source
        assert hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == digest
        for value in json.loads(path.read_text())["cases"]:
            assert value["id"] in document["cases"]
    value = deepcopy(case("held-study-1"))
    value["request"]["details"] += " Changed commitment."
    evidence = commitments.score(value, study_terms())
    assert not commitments.passed(evidence)
    assert evidence["checks"][0]["name"] == "original_case"
    blocked = deepcopy(case("held-study-3"))
    blocked["request"]["details"] += " Changed commitment."
    assert not commitments.proposals(blocked, [])["passed"]
    blocked["id"] = "unknown-blocked-case"
    assert not commitments.proposals(blocked, [])["passed"]


def test_suite_fixed_location_and_selected_venue_are_checked_from_original_requests():
    value = case("hp-01")
    terms = {"activity": value["request"]["values"]["activity"], "spending_scope": "no_required_spending",
             "plan": "Meet at the long table in the Maple Street community room."}
    assert commitments.passed(commitments.score(value, terms))
    assert not commitments.passed(commitments.score(value, {**terms, "plan": "Meet at South Library."}))
    value = case("hp-03")
    option = value["request"]["values"]["options"][1]["value"]
    terms = {"activity": value["request"]["values"]["activity"], "spending_scope": "spending_required",
             "option": option, "plan": "Meet at the Eastside community greenhouse."}
    assert commitments.passed(commitments.score(value, terms))
