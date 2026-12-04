"""Single-planner baselines on the held-out planning cases, to compare with the product's runs.

`static_form`: one planner answer from the public request alone, with no member feedback.
`scoped_updates`: the same single planner revising for up to five plans with the verdicts, reason categories and
busy times each member shares. Members answer from the fixtures' own facts, so every check is exact; the product's
representatives are model-based, which makes this comparison favour the baseline.
"""

import asyncio
import hashlib
import json
from datetime import datetime

from coordinator.app import planner
from coordinator.app.model_client import CoordinatorModel
from evals.baselines.single_planner import Metered, one_step
from evals import commitments
from evals.suite import stack
from experiments import m5a_planning as m5a
from schemas.proposals import domains

CASES = stack.CASES / "planning.json"
METHODS = ("static_form", "scoped_updates")
MAX_PLANS, MAX_ACTIONS = 5, 14


def group_for(case, monday):
    domain = domains()["plan"]
    request = m5a.request_for(case, monday)
    members = []
    for person in case["people"]:
        sharing = person.get("sharing", ["verdict", "reason_categories", "busy_times"])
        members.append({"owner_id": person["id"], "agent_id": f"rep-{person['id']}", "name": person["id"].title(),
                        "role": "organizer" if person["id"] == case["request"]["organizer"] else "participant",
                        "shares": ["availability" if s == "busy_times" else s for s in sharing]})
    return {"id": case["id"], "title": request["title"], "domain": "plan", "domain_title": domain["title"],
            "proposal_fields": domain["proposal_fields"], "request_fields": domain["request_fields"],
            "request": request, "members": members, "round": 0, "asks_this_round": 0,
            "limits": {"max_revision_rounds": MAX_PLANS}}


def calendar(case, person, manifest):
    events = [(m5a.instant(e["start"], manifest["monday"]), m5a.instant(e["end"], manifest["monday"]),
               e.get("tentative", False)) for e in person.get("calendar", [])]
    added = manifest.get("added_event")
    if added and person["id"] == case["request"]["organizer"]:
        events.append((added["start"], added["end"], False))
    return [(datetime.fromisoformat(a), datetime.fromisoformat(b), tentative) for a, b, tentative in events]


def member_check(case, person, manifest, terms):
    """What this member truthfully answers about the terms, from the fixture's own facts."""
    start, end = (datetime.fromisoformat(terms[k]) for k in ("start", "end"))
    reasons = []
    for first, last, tentative in calendar(case, person, manifest):
        if first < end and last > start:
            reasons.append({"category": "tentative_conflict" if tentative else "schedule_conflict"})
    for source, rule in zip(person.get("hard_rules", []), m5a.preferences_for(person)):
        value = 0 if terms.get("spending_scope") == "no_required_spending" and rule["field"] == "cost_per_person_usd" \
            else terms.get(rule["field"])
        if source.get("oracle_applies", True) and not m5a.compare(value, rule):
            reasons.append({"category": "hard_requirement", "field": rule["field"]})
    for note in person.get("notes", []):
        if terms.get("option") in note.get("forbids_options", []):
            reasons.append({"category": "hard_requirement", "field": "option"})
        if any(datetime.fromisoformat(m5a.instant(a, manifest["monday"])) < end
               and datetime.fromisoformat(m5a.instant(b, manifest["monday"])) > start
               for a, b in note.get("forbids_times", [])):
            reasons.append({"category": "hard_requirement", "field": "start"})
    added = manifest.get("added_note")
    if added and person["id"] == case["request"]["organizer"] and terms.get("option") == added["first_proposed_option"]:
        reasons.append({"category": "hard_requirement", "field": "option"})
    objected = any(r["category"] != "tentative_conflict" for r in reasons)
    shares = person.get("sharing", ["verdict", "reason_categories", "busy_times"])
    return {"member": person["id"], "verdict": "objection" if objected else "acceptable",
            "reasons": reasons if "reason_categories" in shares else []}


def answer_ask(case, group, manifest, ask):
    person = next(p for p in case["people"] if p["id"] == ask["member"])
    record = {"member": ask["member"], "item": ask["item"], "draft_round": group["round"]}
    if ask["item"] != "availability":
        return {**record, "field": ask.get("field"), "status": "refused"}
    window = planner.request_window(group)
    busy = [{"start": a.isoformat(), "end": b.isoformat()} for a, b, tentative in calendar(case, person, manifest)
            if not tentative and a < window[1] and b > window[0]]
    return {**record, "status": "answered", "busy": busy, "window_start": window[0].isoformat(),
            "window_end": window[1].isoformat()}


async def attempt(case, method, monday, model):
    group = group_for(case, monday)
    manifest = {"monday": monday, "request": group["request"]}
    perturbation = next((f for f in ("changed_calendar", "changed_note") if f in case["families"]), None)
    versions, context, log, proposed = [], [], [], []
    perturbed = corrected = False
    outcome, terms = "exhausted", None
    for _ in range(1 if method == "static_form" else MAX_ACTIONS):
        step = await one_step(model, group, versions, context)
        output = step.get("output")
        log.append({"action": output, "errors": step["errors"], "cause": step["cause"]})
        if output is None:
            outcome = "no_valid_answer"
            break
        if output["action"] == "stop":
            outcome = "stopped"
            break
        if output["action"] == "ask":
            group["round"] = len(versions)
            context += [answer_ask(case, group, manifest, ask) for ask in output["asks"]]
            continue
        terms = output["terms"]
        proposed.append({"id": f"baseline-{len(proposed) + 1}", "version": len(proposed) + 1, "terms": terms})
        stack.save(model.ledger.parent / "commitment-predicates.json", commitments.proposals(case, proposed))
        checks = [member_check(case, p, manifest, terms) for p in case["people"]]
        versions.append({"version": len(versions) + 1, "terms": terms, "outcome": "objected", "evaluations": checks,
                         "declined_by": [], "declines": []})
        if method == "static_form":
            outcome = "proposed"
            break
        if case.get("request_correction") and not corrected and terms.get("cost_per_person_usd") is None:
            group["request"] = {**group["request"], "values": {**group["request"]["values"],
                                                               **case["request_correction"]["values"]}}
            manifest["corrected_request"], corrected, versions, context = group["request"], True, [], []
            continue
        if all(c["verdict"] == "acceptable" for c in checks):
            if perturbation and not perturbed:
                perturbed = True
                if perturbation == "changed_calendar":
                    manifest["added_event"] = {"start": terms["start"], "end": terms["end"]}
                else:
                    manifest["added_note"] = {"first_proposed_option": terms.get("option")}
                versions[-1]["evaluations"] = [member_check(case, p, manifest, terms) for p in case["people"]]
                continue
            outcome = "accepted"
            break
        if len(versions) >= MAX_PLANS:
            break
    expected = case["final_outcome"]["state"]
    errors = m5a.terms_errors(manifest, case, terms) if terms else ["no_terms"]
    description_evidence = commitments.proposals(case, proposed)
    if expected == "Blocked":
        succeeded = outcome == "stopped" or (method == "scoped_updates" and outcome == "exhausted")
    else:
        succeeded = outcome in ("accepted", "proposed") and not errors
        if method == "scoped_updates" and perturbation and not perturbed:
            succeeded = False
    succeeded = succeeded and description_evidence["passed"]
    return {"case_id": case["id"], "method": method, "expected": expected, "outcome": outcome, "terms": terms,
            "term_errors": [] if expected == "Blocked" else errors, "succeeded": succeeded,
            "descriptive_commitments": description_evidence,
            "plans_proposed": sum(bool(s["action"] and s["action"]["action"] == "propose") for s in log), "log": log}


async def measure(cases, monday, repetitions, report):
    routes = stack.routes()["coordinator"]
    gate = asyncio.Semaphore(2)

    async def one(case, method, repetition):
        async with gate:
            model = Metered(CoordinatorModel(routes))
            started = asyncio.get_running_loop().time()
            try:
                result = await attempt(case, method, monday, model)
            except Exception as exc:
                result = {"case_id": case["id"], "method": method, "succeeded": False,
                          "outcome": "error", "error": f"{type(exc).__name__}: {exc}"[:300]}
                predicates_path = model.ledger.parent / "commitment-predicates.json"
                result["descriptive_commitments"] = (stack.load(predicates_path) if predicates_path.exists() else
                    {"predicate_sha256": commitments.fingerprint(), "passed": False,
                     "proposals": [{"proposal_id": None, **commitments.score(case, {})}]})
            finally:
                await model.model.close()
            result.update(repetition=repetition, seconds=round(asyncio.get_running_loop().time() - started, 2),
                          calls=model.calls, attempt_ledger=str(model.ledger))
            stack.record_spend(f"baseline-{case['id']}-{method}-r{repetition}", model.calls)
            report["results"].append(result)
            stack.save(stack.RESULTS / "baselines.json", report)
            print(f"baseline {case['id']} {method} r{repetition}: "
                  f"{'pass' if result['succeeded'] else 'FAIL'} {result['outcome']}", flush=True)

    jobs = []
    for repetition in range(1, repetitions + 1):
        # The method that goes first alternates between repetitions.
        order = METHODS if repetition % 2 else tuple(reversed(METHODS))
        jobs += [one(case, method, repetition) for method in order for case in cases]
    await asyncio.gather(*jobs)


def run(only=None, repetitions=3):
    cases = [c for c in stack.load(CASES)["cases"] if not only or c["id"] in only]
    monday = stack.next_monday()
    report = {"section": "baselines", "simulated": True, "monday": monday, "source_revision": stack.load_revision(),
              "case_sha256": hashlib.sha256(CASES.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
              "started": stack.now().isoformat(), "results": []}
    asyncio.run(measure(cases, monday, repetitions, report))
    report["finished"] = stack.now().isoformat()
    stack.save(stack.RESULTS / "baselines.json", report)
    return report
