"""Held-out planning cases run end to end through the product, each on its own isolated stack.

NIM first and Nebius first are separate conditions with their own results, so one never replaces the other.
"""

import hashlib
import os
import queue
import traceback
from concurrent.futures import ThreadPoolExecutor

from evals.suite import evidence, stack
from evals import commitments
from experiments import m5a_planning as m5a

CASES = stack.CASES / "planning.json"
TIMEOUT = 600


def run_case(case_id, repetition, slot, monday, freeze, stamp):
    base = 11000 + slot * 20
    run_id = f"{stamp}-{case_id}-r{repetition}"
    args = stack.run_args(command="run", cases=CASES, case=case_id, run_id=run_id, monday=monday,
                          coordinator_port=base, owner_base_port=base + 1, a2a_base_port=base + 2, timeout=TIMEOUT,
                          keep_running=False, freeze_sha256=freeze, case_sha256=None, routes=stack.routes(),
                          emulator=stack.EMULATOR, serve_script=None)
    directory = m5a.ROOT / "scratch" / "m5a" / run_id
    try:
        with stack.PROVISIONING:
            manifest = m5a.prepare(args)
    except Exception as exc:
        manifest = m5a.load(directory / "manifest.json") if (directory / "manifest.json").exists() else None
        return {"case_id": case_id, "repetition": repetition, "run_id": run_id, "setup_failed": True,
                "task_passed": False, "failure": {"type": type(exc).__name__, "message": str(exc)[:300]}}, None
    trace = None
    try:
        try:
            m5a.start(manifest)
            m5a.drive(manifest, TIMEOUT)
        except Exception as exc:
            manifest["failure"] = {"type": type(exc).__name__, "message": str(exc)[:300]}
            manifest["seconds"] = (stack.now() - stack.datetime.fromisoformat(
                manifest.get("started_at", manifest["created_at"]))).total_seconds()
            m5a.save(directory / "manifest.json", manifest)
        result = m5a.inspect(manifest)
        trace = evidence.redact(evidence.group_trace(m5a.records(manifest), manifest.get("group_id")),
                                evidence.credentials(manifest))
        trace["human_actions"] = manifest["human_actions"]
    except Exception as exc:
        result = {"case_id": case_id, "run_id": run_id, "task_passed": False, "inspection_failed": True,
                  "failure": {"type": type(exc).__name__, "message": str(exc)[:300],
                              "traceback": traceback.format_exc()[-1500:]}}
        predicates_path = directory / "commitment-predicates.json"
        result["descriptive_commitments"] = (stack.load(predicates_path) if predicates_path.exists() else
            {"predicate_sha256": commitments.fingerprint(), "passed": False,
             "proposals": [{"checks": [{"name": "persisted_terms", "status": "unresolved",
                                          "detail": "authoritative inspection does not complete"}]}]})
    finally:
        try:
            calls = stack.model_calls(manifest)
            stack.save(directory / "model_calls.json", calls)
            stack.record_spend(run_id, calls)
        finally:
            m5a.stop(manifest)
    if not result.get("inspection_failed"):
        m5a.discard(manifest)
    result.update(repetition=repetition, calls=calls_summary(calls), checkpoints={
        k: manifest.get(k) for k in ("offline_checkpoint", "restart_checkpoint", "stale_approval_rejected",
                                     "unknown_money_checkpoint_verified") if k in manifest})
    return result, trace


def calls_summary(calls):
    return {"calls": len(calls),
            "prompt_tokens": sum(c.get("prompt_tokens") or 0 for c in calls),
            "completion_tokens": sum(c.get("completion_tokens") or 0 for c in calls),
            "unknown_usage": sum(c.get("prompt_tokens") is None or c.get("completion_tokens") is None for c in calls),
            "missing_input_usage": sum(c.get("prompt_tokens") is None for c in calls),
            "missing_output_usage": sum(c.get("completion_tokens") is None for c in calls),
            "by_provider": {p: sum(c.get("provider") == p for c in calls) for p in ("nvidia", "nebius")},
            "nebius_usd": round(sum(map(stack.call_cost, calls)), 5),
            "failed": sorted({f"{c.get('provider')}:{c.get('cause')}" for c in calls
                              if c.get("status") in ("failed", "unknown") and c.get("cause")})}


def condition():
    """The results name of the route order this run uses."""
    return "planning-nebius-first" if os.environ.get("EVAL_NEBIUS_FIRST") else "planning"


def run(repetitions=3, workers=3, only=None):
    """Runs every case `repetitions` times and replaces this condition's results after each run."""
    name = condition()
    document = stack.load(CASES)
    selected = [c for c in document["cases"] if not only or c["id"] in only]
    monday, freeze = stack.next_monday(), m5a.source_fingerprint()
    stamp = f"{stack.now():%m%d%H%M%S}"
    report = {"simulated": True, "monday": monday, "source_fingerprint": freeze,
              "source_revision": stack.load_revision(), "started": stack.now().isoformat(),
              "case_sha256": hashlib.sha256(CASES.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
              "planned_runs": len(selected) * repetitions, "results": []}
    slots = queue.Queue()
    for slot in range(workers):
        slots.put(slot)

    def one(job):
        case_id, repetition = job
        slot = slots.get()
        try:
            result, trace = run_case(case_id, repetition, slot, monday, freeze, stamp)
        except stack.BudgetExhausted as exc:
            return {"case_id": case_id, "repetition": repetition, "not_run": str(exc), "task_passed": False}
        finally:
            slots.put(slot)
        if trace is not None:
            stack.save(stack.RESULTS / "traces" / name / f"{case_id}-r{repetition}.json", trace)
        print(f"planning {case_id} r{repetition}: {'pass' if result.get('task_passed') else 'FAIL'} "
              f"state={result.get('state')} seconds={result.get('seconds')} "
              f"{(result.get('failure') or {}).get('message', '')}", flush=True)
        return result

    jobs = [(c["id"], r) for r in range(1, repetitions + 1) for c in selected]
    with ThreadPoolExecutor(workers) as pool:
        for result in pool.map(one, jobs):
            report["results"].append(result)
            report["finished"] = stack.now().isoformat()
            stack.save(stack.RESULTS / f"{name}.json", report)
    return report
