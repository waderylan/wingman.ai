"""A durable provider result survives a crash without another admission or bill."""

import asyncio
import os
from datetime import timedelta

import httpx
import pytest
from google.cloud.firestore import AsyncClient

from coordinator.app.lifecycle import Lifecycle, now
from coordinator.app.model_client import CoordinatorModel
from coordinator.app.outbox import Dispatcher
from coordinator.tests.groups import joined

pytestmark = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs Firestore emulator")
MODEL = "Qwen/Qwen3-235B-A22B-Instruct-2507"
SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}}


def test_final_admitted_response_recovers_before_semantic_commit_without_attempt_49(monkeypatch):
    import uuid
    monkeypatch.setenv("NEBIUS_BASE_URL", "https://model.invalid/v1")
    monkeypatch.setenv("NEBIUS_API_KEY", "test")
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}],
                                        "usage": {"prompt_tokens": 20, "completion_tokens": 4}})

    async def run():
        db = AsyncClient(project="test-recovery-" + uuid.uuid4().hex[:8])
        lifecycle = Lifecycle(db)
        group_id, op_id = await joined(lifecycle)
        await lifecycle.group_ref(group_id).update({"planning_budget": {
            "attempts": 47, "reserved_tokens": 0, "charged_tokens": 0, "active_seconds": 0}})
        model = CoordinatorModel([MODEL], db, httpx.MockTransport(respond))
        dispatcher = Dispatcher(db, lifecycle, None, model)
        failed_once = False

        async def crash_after_record(attempt_id, result):
            nonlocal failed_once
            if not failed_once:
                failed_once = True
                raise RuntimeError("process dies after durable response")
            await lifecycle.finish_model_attempt(attempt_id, result)

        model.set_attempt_accounting(lifecycle.admit_model_attempt, crash_after_record)
        try:
            op, _ = await dispatcher._claim(op_id)
            group = (await lifecycle.group_ref(group_id).get()).to_dict()
            purpose = {**dispatcher._model_purpose(op_id, op, group, "draft"), "correction_turn": 0}
            with pytest.raises(RuntimeError, match="durable response"):
                await model.complete_json([], SCHEMA, purpose)
            await db.collection("outbox").document(op_id).update({"lease_until": now() - timedelta(seconds=1)})
            claimed, _ = await dispatcher._claim(op_id)
            recovered = await model.complete_json([], SCHEMA, {**purpose, "claim_generation": claimed["claim_generation"]})
            assert recovered.text == '{"ok":true}'
            actual = (await lifecycle.group_ref(group_id).get()).to_dict()
            assert actual["state"] == "Revising"
            assert actual["planning_budget"]["attempts"] == 48
            assert actual["planning_budget"]["reserved_tokens"] == 0
            assert actual["planning_budget"]["charged_tokens"] == 24
            saved = [snap.to_dict() for snap in await db.collection("model_calls").get()]
            assert len(saved) == 1 and saved[0]["budget_finished"]
            assert saved[0]["reused_by_claim_generation"] == claimed["claim_generation"]
            assert len(calls) == 1
            # A repair turn and a changed semantic snapshot cannot reuse the original output.
            assert await model._completed_attempt({**purpose, "correction_turn": 1}, saved[0]["schema_digest"], saved[0]["input_digest"]) is None
            assert await model._completed_attempt({**purpose, "planning_revision": 99}, saved[0]["schema_digest"], saved[0]["input_digest"]) is None
            assert await model._completed_attempt(purpose, saved[0]["schema_digest"], "different-model-input") is None
        finally:
            await model.close()
            db.close()

    asyncio.run(run())
