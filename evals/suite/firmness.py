"""How firmly a private note rules out a plan: the representative's real note check on held-out cases, repeated.

Only the note check runs (no services, no cache). A conflict is `firm` or `flexible`; any other status is `none`.
"""

import asyncio
import hashlib
from collections import Counter
from types import SimpleNamespace

from evals.firmness.run import judge
from evals.suite import stack
from evals.suite.planning import calls_summary
from representative.a2a_adapter.worker import CoordinationWorker
from representative.models.client import ModelClient

CASES = stack.CASES / "firmness.json"
RUNS = 5
# One new call per interval keeps the run within the NIM free tier, so the fallback is not what gets measured.
INTERVAL_SECONDS = 1.7


async def measure(cases, ledger):
    model = ModelClient(stack.routes()["service"]["models"], ledger=ledger)
    worker = CoordinationWorker(SimpleNamespace(), model)
    tasks = {}
    try:
        for run in range(RUNS):
            for case in cases:
                tasks[case["id"], run] = asyncio.create_task(judge(worker, case))
                await asyncio.sleep(INTERVAL_SECONDS)
        await asyncio.gather(*tasks.values(), return_exceptions=True)
    finally:
        await model.close()
    results = []
    for case in cases:
        done = [tasks[case["id"], run] for run in range(RUNS)]
        outcomes = Counter("error" if t.exception() else t.result() for t in done)
        results.append({"id": case["id"], "expected": case["expected"], "tricky": case["tricky"],
                        "note": case["note_text"], "activity": case["activity"], "outcomes": dict(outcomes),
                        "correct": outcomes[case["expected"]], "runs": RUNS,
                        "errors": sorted({str(t.exception())[:200] for t in done if t.exception()})})
    return results


def accuracy(rows):
    return round(sum(r["correct"] for r in rows) / max(1, sum(r["runs"] for r in rows)), 4)


def run(only=None):
    cases = [c for c in stack.load(CASES)["cases"] if not only or c["id"] in only]
    stack.RUNS.mkdir(parents=True, exist_ok=True)
    ledger = stack.RUNS / f"firmness-{stack.now():%m%d%H%M%S}.jsonl"
    report = {"section": "firmness", "simulated": True, "source_revision": stack.load_revision(),
              "case_sha256": hashlib.sha256(CASES.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
              "started": stack.now().isoformat()}
    results = asyncio.run(measure(cases, ledger))
    calls = [{**c, "status": c.get("outcome")} for c in stack.local_ledger(ledger)]
    stack.record_spend("firmness", calls)
    matrix = {expected: dict(sum((Counter(r["outcomes"]) for r in results if r["expected"] == expected), Counter()))
              for expected in ("firm", "flexible", "none")}
    report.update(
        finished=stack.now().isoformat(), cases=len(results), runs_per_case=RUNS, accuracy=accuracy(results),
        by_expected={e: accuracy([r for r in results if r["expected"] == e]) for e in matrix},
        tricky_accuracy=accuracy([r for r in results if r["tricky"]]),
        unanimous_cases=sum(max(r["outcomes"].values()) == r["runs"] for r in results),
        outcomes_by_expected=matrix, calls=calls_summary(calls), results=results)
    stack.save(stack.RESULTS / "firmness-heldout.json", report)
    print(f"firmness: {report['accuracy']:.1%} of {report['cases'] * RUNS} checks", flush=True)
    return report
