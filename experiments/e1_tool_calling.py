"""E1: repeated multi-turn tool-calling runs of the representative's coordination worker on one provider.

    python experiments/e1_tool_calling.py --provider nebius --runs 30
    python experiments/e1_tool_calling.py --provider nvidia --runs 30

Each run evaluates one fixed case of the weekend-trip-calendar-conflict fixture for one persona with the real
worker, tools, and model client, using only the given provider (no fallback), so every
provider failure is visible. Counts empty content, finish_reason length, malformed tool
calls, other provider errors, and runs that ended without the model calling submit_evaluation.
NVIDIA runs are spaced to stay under 40 requests per minute. Raw results go to scratch/e1/.
"""

import argparse
import asyncio
import json
import statistics
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from representative.a2a_adapter.worker import CoordinationWorker  # noqa: E402
from representative.models.catalog import MODELS  # noqa: E402
from representative.models.client import ModelClient, ModelError  # noqa: E402
from representative.tools.persona_files import PersonaFiles  # noqa: E402

EXPECTED = {  # verdicts implied by the personas' hard requirements and calendars
    ("alice", "cedar-lake"): "objection", ("alice", "harbor-point"): "acceptable",
    ("alice", "pine-hollow"): "acceptable", ("bob", "cedar-lake"): "objection",
    ("bob", "harbor-point"): "objection", ("bob", "pine-hollow"): "acceptable",
}
SECONDS_BETWEEN_RUNS = {"nebius": 0.0, "nvidia": 8.0}  # at most 5 calls per run -> under 40 per minute


async def main(provider: str, runs: int):
    load_dotenv(ROOT / ".env")
    model_id = next(m for m, spec in MODELS.items() if spec["provider"] == provider)
    out_dir = ROOT / "scratch" / "e1"
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger = out_dir / f"{provider}-calls.jsonl"
    ledger.unlink(missing_ok=True)
    fixture = json.loads((ROOT / "evals" / "scenarios" / "weekend-trip-calendar-conflict.json").read_text())
    fields = json.loads((ROOT / "domains" / "weekend-trip.json").read_text())["proposal_fields"]
    cases = list(EXPECTED)
    client = ModelClient([model_id], ledger=ledger)
    results = []
    for i in range(runs):
        persona, option_id = cases[i % len(cases)]
        terms = next(o["terms"] for o in fixture["cases"] if o["id"] == option_id)
        request = {"message_id": f"e1-{i}", "group_id": "e1", "proposal_id": f"e1-{option_id}",
                   "proposal_version": 1, "purpose": "evaluate", "domain": "weekend-trip",
                   "group_purpose": f"Trip: {fixture['request']['title']}",
                   "fields": fields, "terms": terms}
        worker = CoordinationWorker(PersonaFiles(ROOT / "data" / "personas" / persona), client)
        started = time.monotonic()
        try:
            draft = await worker.evaluate(request)
            error = None
        except ModelError as exc:
            draft, error = {"trace": [], "verdict": None}, exc.cause
        turns = [t for t in draft["trace"] if "finish_reason" in t]
        final = draft["trace"][-1] if draft["trace"] and "model_verdict" in draft["trace"][-1] else {}
        submitted = draft.get("private_note") not in (None, "model gave no evaluation")
        results.append({
            "run": i, "persona": persona, "option": option_id, "error": error, "submitted": submitted,
            "turns": len(turns), "tool_calls": [t["tool_calls"] for t in turns],
            "malformed_tool_calls": sum(t["malformed_tool_calls"] for t in turns),
            "refused_tools": [r for t in draft["trace"] for r in t.get("refused_tools", [])],
            "model_verdict": final.get("model_verdict"), "verdict": draft["verdict"],
            "expected": EXPECTED[(persona, option_id)],
            "tokens": sum((t["usage"].get("prompt_tokens") or 0) + (t["usage"].get("completion_tokens") or 0)
                          for t in turns),
            "seconds": round(time.monotonic() - started, 2)})
        print(json.dumps(results[-1]))
        await asyncio.sleep(SECONDS_BETWEEN_RUNS[provider])
    await client.close()

    calls = [json.loads(line) for line in ledger.read_text().splitlines()]
    causes = Counter(c["cause"] for c in calls if c["cause"])
    summary = {
        "provider": provider, "model": model_id, "runs": runs,
        "finished_at_los_angeles": datetime.now(ZoneInfo("America/Los_Angeles")).isoformat(timespec="seconds"),
        "model_calls": len(calls), "failed_calls_by_cause": dict(causes),
        "malformed_tool_calls": sum(r["malformed_tool_calls"] for r in results),
        "runs_with_error": sum(1 for r in results if r["error"]),
        "runs_submitted_by_model": sum(1 for r in results if r["submitted"]),
        "model_verdict_matches_expected": sum(1 for r in results if r["model_verdict"] == r["expected"]),
        "final_verdict_matches_expected": sum(1 for r in results if r["verdict"] == r["expected"]),
        "turns_median": statistics.median(r["turns"] for r in results),
        "turns_max": max(r["turns"] for r in results),
        "seconds_median": statistics.median(r["seconds"] for r in results),
        "seconds_max": max(r["seconds"] for r in results),
        "tokens_total": sum(r["tokens"] for r in results),
    }
    (out_dir / f"{provider}.json").write_text(json.dumps({"summary": summary, "runs": results}, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=["nebius", "nvidia"], required=True)
    parser.add_argument("--runs", type=int, default=30)
    args = parser.parse_args()
    asyncio.run(main(args.provider, args.runs))
