"""Evaluation-only single-planner action selection over an explicit shared snapshot.

    python evals/baselines/single_planner.py --input snapshot.json

This program returns one candidate action. It does not run a coordinator, install
terms, obtain a grant or approve as an owner. A comparison driver supplies equivalent
authorized observations and independently scores the result.
"""

import argparse
import asyncio
import json
import os
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from coordinator.app import planner  # noqa: E402
from coordinator.app.model_client import CoordinatorModel, DEFAULT_ROUTES, ModelError  # noqa: E402


class Metered:
    """Persist every physical attempt before dispatch and retain its latest outcome."""

    def __init__(self, model, ledger=None):
        self.model, self.calls = model, []
        self.ledger = Path(ledger) if ledger else ROOT / "scratch" / "baselines" / uuid.uuid4().hex / "model_calls.jsonl"
        self._attempts = {}
        model.set_attempt_accounting(self._admit, self._finish)

    def _save(self, record):
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    async def _admit(self, purpose, metadata):
        attempt_id = uuid.uuid4().hex
        record = {"attempt_id": attempt_id, "at": time.time(), **purpose, **metadata,
                  "status": "intent", "prompt_tokens": None, "completion_tokens": None}
        self._save({**record, "event": "intent"})
        self.calls.append(record)
        self._attempts[attempt_id] = record
        return attempt_id

    async def _finish(self, attempt_id, outcome):
        record = self._attempts[attempt_id]
        usage = outcome.get("usage") or {}
        if outcome.get("refused"):
            usage = {"prompt_tokens": 0, "completion_tokens": 0}
        record.update(outcome, prompt_tokens=usage.get("prompt_tokens"),
                      completion_tokens=usage.get("completion_tokens"))
        self._save({**record, "event": "outcome"})

    async def complete_json(self, messages, schema, purpose):
        return await self.model.complete_json(messages, schema, {**purpose, "op_id": uuid.uuid4().hex})


def messages(group, versions, context, now):
    return [{"role": "system", "content": planner.SYSTEM.format(
        max_asks=planner.MAX_ASKS, timezone=group["request"]["timezone"], now=now.isoformat())},
        {"role": "user", "content": json.dumps(planner.planner_input(group, versions, context, now), default=str)}]


async def one_step(model, group, versions, context, now=None):
    """Apply shared safety validators and one bounded correction to a candidate action."""
    if isinstance(model, CoordinatorModel):
        model = Metered(model)
    first_attempt = len(model.calls)
    started = time.monotonic()
    now = now or datetime.now(ZoneInfo(group["request"]["timezone"]))
    group = {**group, "round": len(versions)}
    record = {"calls": 0, "seconds": [], "tokens": 0, "unknown_usage_calls": 0, "errors": [], "cause": None}
    try:
        required_asks = planner.unasked_busy(group, versions, context)
        if required_asks:
            record.update(valid_on=0, output={"action": "ask", "asks": [
                {"member": member, "item": "availability"} for member in required_asks[:planner.MAX_ASKS]]},
                          code_prerequisite=True)
            return record
        conversation = messages(group, versions, context, now)
        schema = planner.output_schema(group)
        tried = [version["terms"] for version in versions]
        asked = [answer for answer in context if answer.get("draft_round") == group["round"]]
        for attempt in range(2):
            try:
                answer = await model.complete_json(conversation, schema, {"purpose": "evaluation_single_planner"})
            except ModelError as exc:
                record["cause"] = exc.cause
                return record
            output, errors = planner.parse(answer.text)
            errors = errors or planner.output_errors(group, output, tried, asked,
                bool(planner.open_times(group, versions, context)), planner.unasked_busy(group, versions, context))
            if not errors:
                record.update(valid_on=attempt + 1, output=planner.clean(output))
                return record
            record["errors"].append(errors)
            conversation += [{"role": "assistant", "content": answer.text},
                {"role": "user", "content": "Correct the invalid action: " + "; ".join(errors[:6])}]
        return record
    finally:
        attempts = model.calls[first_attempt:]
        record.update(calls=len(attempts), seconds=[call.get("seconds") for call in attempts],
                      tokens=sum((call.get(key) or 0) for call in attempts
                                 for key in ("prompt_tokens", "completion_tokens")),
                      unknown_usage_calls=sum(call.get("prompt_tokens") is None
                                              or call.get("completion_tokens") is None for call in attempts),
                      wall_seconds=time.monotonic() - started, attempt_ledger=str(model.ledger))


async def main():
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--models", default=os.environ.get("COORDINATOR_MODELS", DEFAULT_ROUTES))
    args = parser.parse_args()
    snapshot = json.loads(args.input.read_text(encoding="utf-8"))
    model = Metered(CoordinatorModel(args.models.split(",")))
    try:
        result = await one_step(model, snapshot["group"], snapshot.get("versions", []), snapshot.get("context", []))
        print(json.dumps({"method": "single_planner", "simulated": True, "result": result, "attempts": model.calls}))
    finally:
        await model.model.close()


if __name__ == "__main__":
    asyncio.run(main())
