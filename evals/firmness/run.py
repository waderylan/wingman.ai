"""Repeated real-model runs of the note check against held-out firmness cases.

Usage: python evals/firmness/run.py [runs per case, default 5]
Each run is one note check on one case (no cache). A conflict is "firm" or "flexible"; any other status is "none".
Writes the latest result to evals/results/firmness.json and prints per-case agreement across runs.
"""
import asyncio
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

for env in (ROOT / ".env", *(p / ".env" for p in ROOT.parents)):
    if env.exists():
        load_dotenv(env)
        break

from representative.a2a_adapter.worker import CoordinationWorker
from representative.models.client import ModelClient

CASES = json.loads((Path(__file__).with_name("cases.json")).read_text(encoding="utf-8"))
FIELDS = json.loads((ROOT / "domains" / "plan.json").read_text(encoding="utf-8"))["proposal_fields"]
CONFIG = json.loads((ROOT / "representative" / "config" / "service.json").read_text(encoding="utf-8"))


def request_for(case: dict) -> dict:
    return {"message_id": "m", "group_id": "firmness-eval", "proposal_id": "p", "proposal_version": 1,
            "purpose": "evaluate", "domain": "plan", "group_purpose": case["activity"], "fields": FIELDS,
            "terms": {"activity": case["activity"], "plan": case["activity"], "spending_scope": "no_required_spending",
                      "cost_per_person_usd": None, "start": case["start"], "end": case["end"]}}


async def judge(worker, case: dict) -> str:
    note = {"id": "n1", "title": case["note_title"], "content": case["note_text"]}
    check, _ = await worker._check_note(request_for(case), note, [])
    return check["selection"]["firmness"] if check["status"] == "conflict" else "none"


async def main(runs: int) -> None:
    model = ModelClient(CONFIG["models"])
    worker = CoordinationWorker(SimpleNamespace(), model)
    try:
        tasks = {(c["id"], i): asyncio.create_task(judge(worker, c)) for c in CASES for i in range(runs)}
        await asyncio.gather(*tasks.values(), return_exceptions=True)
    finally:
        await model.close()
    results = []
    for case in CASES:
        outcomes = [t.result() if not t.exception() else "error"
                    for t in (tasks[(case["id"], i)] for i in range(runs))]
        counts = Counter(outcomes)
        results.append({"id": case["id"], "expected": case["expected"], "tricky": case["tricky"],
                        "outcomes": dict(counts), "correct": counts[case["expected"]], "runs": runs})
    total = len(CASES) * runs
    summary = {"runs_per_case": runs, "cases": len(CASES),
               "accuracy": sum(r["correct"] for r in results) / total,
               "unanimous_cases": sum(max(r["outcomes"].values()) == runs for r in results),
               "firm_judged_flexible_or_none": sum(r["runs"] - r["correct"] for r in results if r["expected"] == "firm"),
               "by_expected": {e: sum(r["correct"] for r in results if r["expected"] == e) /
                               sum(r["runs"] for r in results if r["expected"] == e) for e in ("firm", "flexible", "none")},
               "tricky_accuracy": sum(r["correct"] for r in results if r["tricky"]) /
                                  max(1, sum(r["runs"] for r in results if r["tricky"]))}
    out = ROOT / "evals" / "results" / "firmness.json"
    out.write_text(json.dumps({"summary": summary, "cases": results}, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    for r in results:
        if r["correct"] != r["runs"]:
            print(f'{r["id"]}: expected {r["expected"]}, got {r["outcomes"]}')


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 5))
