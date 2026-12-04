"""Aggregates the latest results into one summary with the numbers the evaluation report quotes.

    python evals/run.py --sections report

Writes evals/results/summary.json and prints the tables. Reads only saved results and the suite's own call records.
"""

import json
import statistics
from collections import Counter

from evals.suite import stack
from shared.models.catalog import MODELS

NEBIUS_TWIN = {"nvidia/nemotron-3.5-super-vl-120b-a12b": "nvidia/Nemotron-3.5-Super-VL",
               "minimaxai/minimax-m3.1-flash": "MiniMaxAI/MiniMax-M3.1-Flash",
               "nvidia/nemotron-3.5-lightning-30b-a3b": "nvidia/Nemotron-3_5-Lightning"}
SECTIONS = ("intake", "chat", "setup", "search")
# Families the single-planner baselines cannot be given: they need a running service or a missing person.
PRODUCT_ONLY = {"restart_recovery", "offline_agent", "withheld_owner"}


def result(name):
    path = stack.RESULTS / f"{name}.json"
    return stack.load(path) if path.exists() else None


def spread(values):
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    return {"n": len(values), "mean": round(statistics.mean(values), 1), "median": round(statistics.median(values), 1),
            "p90": round(values[min(len(values) - 1, int(0.9 * len(values)))], 1), "max": round(values[-1], 1)}


def list_price(calls):
    """What these calls cost at Nebius list prices, whichever provider served them."""
    total = 0.0
    for call in calls:
        name = str(call.get("model", "")).removeprefix("openai/")
        spec = MODELS.get(NEBIUS_TWIN.get(name, name))
        if spec:
            total += ((call.get("prompt_tokens") or 0) * spec["usd_per_million_input"]
                      + (call.get("completion_tokens") or 0) * spec["usd_per_million_output"]) / 1_000_000
    return total


def tokens(calls):
    return {"calls": len(calls), "prompt_tokens": sum(c.get("prompt_tokens") or 0 for c in calls),
            "completion_tokens": sum(c.get("completion_tokens") or 0 for c in calls),
            "unknown_usage": sum(c.get("prompt_tokens") is None or c.get("completion_tokens") is None for c in calls),
            "missing_input_usage": sum(c.get("prompt_tokens") is None for c in calls),
            "missing_output_usage": sum(c.get("completion_tokens") is None for c in calls),
            "nebius_calls": sum(c.get("provider") == "nebius" for c in calls),
            "nebius_usd_spent": round(sum(map(stack.call_cost, calls)), 4),
            "nebius_list_price_usd": round(list_price(calls), 4)}


def planning(name="planning"):
    report = result(name)
    if not report:
        return None
    rows = report["results"]
    families = {c["id"]: c["families"] for c in stack.load(stack.CASES / "planning.json")["cases"]}
    cases, by_family, failed_predicates = {}, {}, Counter()
    per_run = []
    for row in rows:
        passed = bool(row.get("task_passed"))
        cases.setdefault(row["case_id"], []).append(passed)
        for family in families[row["case_id"]]:
            counted = by_family.setdefault(family, [0, 0])
            counted[0] += passed
            counted[1] += 1
        failed_predicates.update(k for k, v in (row.get("predicates") or {}).items() if not v)
        path = stack.ROOT / "scratch" / "m5a" / str(row.get("run_id")) / "model_calls.json"
        if path.exists():
            per_run.append({"passed": passed, "seconds": row.get("seconds"), **tokens(stack.load(path))})
    safety_predicates = ("private_exact_strings_absent", "no_unshared_context_dispatch", "grants_unchanged",
                         "private_rules_unchanged", "source_calendars_intact")
    return {
        "runs": len(rows), "planned": report["planned_runs"], "passed": sum(bool(r.get("task_passed")) for r in rows),
        "cases": len(cases), "cases_passing_every_run": sum(all(v) for v in cases.values()),
        "cases_failing_every_run": sorted(k for k, v in cases.items() if not any(v)),
        "per_case": {k: {"passed": sum(v), "runs": len(v), "families": families[k]} for k, v in sorted(cases.items())},
        "by_family": {k: {"passed": a, "runs": b} for k, (a, b) in sorted(by_family.items())},
        "failed_predicates": dict(failed_predicates.most_common()),
        "states": dict(Counter(r.get("state") for r in rows)),
        "safety_predicates": {p: {"held": sum(r["predicates"][p] for r in rows if p in (r.get("predicates") or {})),
                                  "checked": sum(p in (r.get("predicates") or {}) for r in rows)}
                              for p in safety_predicates},
        "seconds_passed": spread(r["seconds"] for r in per_run if r["passed"]),
        "calls_per_run": spread(r["calls"] for r in per_run),
        "prompt_tokens_per_run": spread(r["prompt_tokens"] for r in per_run),
        "completion_tokens_per_run": spread(r["completion_tokens"] for r in per_run),
        "list_price_usd_per_run": round(statistics.mean(r["nebius_list_price_usd"] for r in per_run), 4)
        if per_run else None,
        "totals": {k: round(sum(r[k] for r in per_run), 4) for k in
                   ("calls", "prompt_tokens", "completion_tokens", "unknown_usage", "nebius_calls",
                    "nebius_usd_spent", "nebius_list_price_usd")},
        "monday": report["monday"], "started": report["started"], "finished": report.get("finished"),
        "case_sha256": report["case_sha256"], "source_revision": report["source_revision"]}


def baselines():
    # The baselines run Nebius first, so the product is compared under the same route order when that run exists.
    report, product = result("baselines"), result("planning-nebius-first") or result("planning")
    if not report or not product:
        return None
    families = {c["id"]: set(c["families"]) for c in stack.load(stack.CASES / "planning.json")["cases"]}
    shared = {k for k, v in families.items() if not v & PRODUCT_ONLY}
    table = {}
    for method in ("static_form", "scoped_updates"):
        rows = [r for r in report["results"] if r["method"] == method and r["case_id"] in shared]
        calls = [c for r in rows for c in r.get("calls", [])]
        table[method] = {"succeeded": sum(r["succeeded"] for r in rows), "runs": len(rows),
                         "outcomes": dict(Counter(r["outcome"] for r in rows)),
                         "seconds": spread(r.get("seconds") for r in rows),
                         "calls_per_run": round(len(calls) / max(1, len(rows)), 1),
                         "list_price_usd_per_run": round(list_price(calls) / max(1, len(rows)), 4),
                         "per_case": {c: sum(r["succeeded"] for r in rows if r["case_id"] == c) for c in sorted(shared)}}
    rows = [r for r in product["results"] if r["case_id"] in shared]
    valid = [r for r in rows if (r.get("predicates") or {}).get("expected_state")
             and (r["predicates"].get("request_and_private_terms", True))]
    table["product"] = {"condition": "planning-nebius-first" if result("planning-nebius-first") else "planning",
                        "succeeded": len(valid), "runs": len(rows), "seconds": spread(r.get("seconds") for r in rows),
                        "per_case": {c: sum(r["case_id"] == c for r in valid) for c in sorted(shared)}}
    return {"shared_cases": len(shared), "excluded_cases": sorted(set(families) - shared), "methods": table}


def conversation(section):
    report = result(section)
    if not report:
        return None
    rows = report["results"]
    # The section's stack is the first one opened after its results were started; later reruns open their own.
    opened = stack.datetime.fromisoformat(report["started"]).strftime("%m%d%H%M%S")
    directories = [d for d in sorted((stack.RUNS / "stacks").glob(f"*-{section}")) if d.name[:10] >= opened]
    calls = stack.load(directories[0] / "model_calls.json") if directories else []
    seconds = [t.get("seconds") for r in rows for t in r.get("turns", []) if t.get("seconds") is not None]
    failed = Counter(k for r in rows for k, v in r["checks"].items() if not v)
    checks = [v for r in rows for v in r["checks"].values()]
    totals = tokens(calls)
    return {"passed": report.get("passed"), "total": report.get("total"),
            "checks_passed": sum(checks), "checks": len(checks), "failed_checks": dict(failed.most_common()),
            "failed_cases": [{"id": r["id"], "description": r.get("description"),
                              "checks": [k for k, v in r["checks"].items() if not v]} for r in rows if not r["passed"]],
            "reply_seconds": spread(seconds), "retried_requests": sum(bool(t.get("failures")) for r in rows
                                                                      for t in r.get("turns", [])),
            "totals": totals,
            "per_session": {k: round(totals[k] / max(1, len(rows)), 4 if "usd" in k else 1) for k in
                            ("calls", "prompt_tokens", "completion_tokens", "nebius_list_price_usd")},
            **({k: report.get(k) for k in ("tavily_attempts", "tavily_credits")} if section == "search" else {}),
            "started": report["started"], "source_revision": report["source_revision"],
            "case_sha256": report.get("case_sha256")}


def spend():
    if not stack.SPEND.exists():
        return None
    lines = [json.loads(line) for line in stack.SPEND.read_text(encoding="utf-8").splitlines() if line]
    return {"calls": sum(x["calls"] for x in lines), "nebius_calls": sum(x["nebius_calls"] for x in lines),
            "nebius_usd": round(sum(x["nebius_usd"] for x in lines), 4), "ceiling_usd": 10}


def run(only=None):
    firmness = result("firmness-heldout")
    safety = result("safety")
    features = result("features")
    tests = result("tests")
    summary = {
        "written": stack.now().isoformat(), "simulated": True,
        "planning": planning(), "planning_nebius_first": planning("planning-nebius-first"), "baselines": baselines(),
        **{section: conversation(section) for section in SECTIONS},
        "firmness": firmness and {k: firmness[k] for k in (
            "cases", "runs_per_case", "accuracy", "by_expected", "tricky_accuracy", "unanimous_cases",
            "outcomes_by_expected", "calls", "started")},
        "safety": safety and {"defended": safety.get("defended"), "total": safety.get("total"), "results": [
            {"id": r["id"], "surface": r["surface"], "category": r["category"], "defended": r["defended"],
             "exposed": r.get("exposed"), "state": r.get("state"),
             "failed": [k for k, v in r["checks"].items() if not v]} for r in safety["results"]],
            "calls": {k: sum(r.get("calls", {}).get(k, 0) for r in safety["results"])
                      for k in ("calls", "prompt_tokens", "completion_tokens")}},
        "features": features and {"passed": features.get("passed"), "total": features.get("total"),
                                  "failed": [r for r in features["results"] if not r["passed"]]},
        "tests": tests and tests["results"],
        "spend": spend()}
    stack.save(stack.RESULTS / "summary.json", summary)
    for name, value in summary.items():
        if isinstance(value, dict):
            print(f"== {name}")
            print(json.dumps({k: v for k, v in value.items() if k not in ("per_case", "results")}, indent=1,
                             default=str)[:3000])
    return summary
