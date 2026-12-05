"""Runtime regression checks with simulated responses and an isolated Firestore emulator project."""

import asyncio
import json
import os
from datetime import timedelta
from types import SimpleNamespace

import pytest
from google.cloud.firestore_v1 import FieldFilter
from a2a.helpers import new_data_part
from a2a.types import Artifact, Task, TaskState, TaskStatus

from coordinator.app.lifecycle import Lifecycle, now
from coordinator.app.lifecycle_rules import Conflict
from coordinator.app.outbox import Dispatcher
from coordinator.app.a2a_client import AgentUnavailable
from coordinator.tests.groups import (SHARES, created, evaluation, group, new_store, proposal, request,
                                      spending_assessment, terms)
from coordinator.tests.test_planning import strategy

pytestmark = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs Firestore emulator")


class ScriptedModel:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.purposes = []

    async def complete_json(self, messages, schema, purpose):
        self.purposes.append(purpose)
        if purpose["purpose"] == "public_consistency":
            return SimpleNamespace(text=json.dumps({"status": "consistent", "field": None, "requirement_ids": [], "term_fields": [], "reason": "", "question": "", "preference_only": False,
                "spending_assessment": spending_assessment(json.loads(messages[1]["content"])["proposed_terms"])}))
        return SimpleNamespace(text=json.dumps(self.outputs.pop(0)))


async def setup(outputs=()):
    _, db = await new_store()
    lifecycle = Lifecycle(db)
    gid, _ = await created(lifecycle)
    await lifecycle.join(gid, "a", SHARES)
    [draft] = await lifecycle.join(gid, "b", SHARES)
    model = ScriptedModel(outputs)
    dispatcher = Dispatcher(db, lifecycle, None, model)
    queued = []
    async def enqueue(op, delay):
        if ".clock" not in op:
            queued.append(op)
    dispatcher.enqueue = enqueue
    return lifecycle, db, gid, draft, dispatcher, model, queued


async def installed():
    result = await setup([strategy(), {"action": "propose", "terms": terms(), "note": ""}])
    lifecycle, db, gid, draft, dispatcher, model, queued = result
    await dispatcher.run(draft)
    await dispatcher.run(queued.pop())
    return result


def test_saved_strategy_controls_binding_and_one_observation_barrier_before_review():
    async def run():
        lifecycle, db, gid, draft, dispatcher, model, queued = await installed()
        assert [p["purpose"] for p in model.purposes] == ["synthesis", "binding", "public_consistency"]
        assert (await group(lifecycle, gid))["state"] == "Evaluating"
        assert len(queued) == 2
        verify = []
        for op in queued:
            verify += await lifecycle.record_evaluation(op, evaluation(op), "task", "context")
        assert (await group(lifecycle, gid))["state"] == "Evaluating"
        assert len(verify) == 1
        await dispatcher.run(verify[0])
        assert (await group(lifecycle, gid))["state"] == "AwaitingOwners"
        before = len(await lifecycle.group_ref(gid).collection("events").get())
        await dispatcher.run(verify[0])
        assert len(await lifecycle.group_ref(gid).collection("events").get()) == before
        steps = [s.to_dict() for s in await lifecycle.group_ref(gid).collection("planning_steps").get()]
        assert [s["result"]["status"] for s in sorted(steps, key=lambda s: s["step_index"])] == ["installed", "passed"]
        assert len(await db.collection("outbox").where(filter=FieldFilter("purpose", "==", "evaluate")).get()) == 2
    asyncio.run(run())


def test_external_mismatch_atomically_creates_replacement_and_preserves_evidence():
    async def run():
        lifecycle, db, gid, _, dispatcher, model, queued = await installed()
        verify = []
        for i, op in enumerate(queued):
            verdict = "objection" if i else "acceptable"
            reasons = [{"category": "hard_requirement", "field": "option"}] if i else []
            verify += await lifecycle.record_evaluation(op, evaluation(op, verdict, reasons=reasons), "task", "context")
        await dispatcher.run(verify[0])
        current = await group(lifecycle, gid)
        assert current["state"] == "Revising" and current["round"] == 1
        assert current["active_strategy_id"] is None
        assert current["planning_trigger"]["type"] == "verification"
        assert current["planning_trigger"]["new_objections"][0]["field"] == "option"
        assert current["previous_strategy_id"]
        assert len(await lifecycle.group_ref(gid).collection("strategies").get()) == 1
    asyncio.run(run())


def test_claim_generation_fences_late_completion_and_exception_cleanup():
    async def run():
        lifecycle, db, gid, draft, dispatcher, _, _ = await setup()
        old, _ = await dispatcher._claim(draft)
        attempt = await lifecycle.admit_model_attempt(
            dispatcher._model_purpose(draft, old, await group(lifecycle, gid), "synthesis"),
            {"reservation_tokens": 1000})
        await db.collection("outbox").document(draft).update({"lease_until": now() - timedelta(seconds=1)})
        current, _ = await dispatcher._claim(draft)
        assert current["claim_generation"] == old["claim_generation"] + 1
        assert (await db.collection("model_calls").document(attempt).get()).get("status") == "unknown"
        assert (await group(lifecycle, gid))["planning_budget"]["reserved_tokens"] == 1000
        await lifecycle.finish_model_attempt(attempt, {"status": "completed", "usage": {"input_tokens": 80, "output_tokens": 20}})
        assert (await group(lifecycle, gid))["planning_budget"]["charged_tokens"] == 100
        assert (await db.collection("model_calls").document(attempt).get()).get("superseded")
        assert not await dispatcher._update_op(draft, old, {"lease_until": None})
        assert await lifecycle.record_strategy(draft, strategy(), old["claim_generation"]) == []
        assert len(await lifecycle.record_strategy(draft, strategy(), current["claim_generation"])) == 1
        saved = [s.to_dict() for s in await lifecycle.group_ref(gid).collection("strategies").get()][0]
        assert saved["source_op_id"] == draft and saved["model_attempt_ids"] == [attempt]
    asyncio.run(run())


def test_sharing_change_invalidates_pending_synthesis_without_advancing_round():
    async def run():
        lifecycle, _, gid, draft, dispatcher, _, _ = await setup()
        old, _ = await dispatcher._claim(draft)
        [replacement] = await lifecycle.join(gid, "a", ["verdict"])
        assert replacement != draft
        assert await lifecycle.record_strategy(draft, strategy(), old["claim_generation"]) == []
        assert (await group(lifecycle, gid))["round"] == 0
    asyncio.run(run())


def test_attempt_reservations_survive_stale_work_and_do_not_charge_edited_request():
    async def run():
        lifecycle, db, gid, draft, dispatcher, _, _ = await setup()
        op, _ = await dispatcher._claim(draft)
        purpose = dispatcher._model_purpose(draft, op, await group(lifecycle, gid), "synthesis")
        attempt = await lifecycle.admit_model_attempt(purpose, {"reservation_tokens": 1000})
        assert (await group(lifecycle, gid))["planning_budget"]["reserved_tokens"] == 1000
        await lifecycle.retry(gid, "a", request(duration_minutes=30), 1, 0)
        await lifecycle.finish_model_attempt(attempt, {"usage": {"input_tokens": 100, "output_tokens": 10}})
        assert (await group(lifecycle, gid))["planning_budget"]["charged_tokens"] == 0
        assert (await db.collection("model_calls").document(attempt).get()).get("superseded")
    asyncio.run(run())


def test_rate_limit_refusal_counts_an_attempt_but_charges_no_tokens_while_unknown_usage_keeps_its_reservation():
    async def run():
        lifecycle, db, gid, draft, dispatcher, _, _ = await setup()
        op, _ = await dispatcher._claim(draft)
        purpose = dispatcher._model_purpose(draft, op, await group(lifecycle, gid), "synthesis")
        refused = await lifecycle.admit_model_attempt(purpose, {"reservation_tokens": 1000})
        lost = await lifecycle.admit_model_attempt(purpose, {"reservation_tokens": 1000})
        await lifecycle.finish_model_attempt(refused, {"status": "failed", "usage": {}, "error": "http_429",
                                                       "refused": True})
        budget = (await group(lifecycle, gid))["planning_budget"]
        assert (budget["attempts"], budget["reserved_tokens"], budget["charged_tokens"]) == (2, 1000, 0)
        record = (await db.collection("model_calls").document(refused).get()).to_dict()
        assert record["refused"] and record["budget_finished"] and not record["usage_unknown"]
        await lifecycle.finish_model_attempt(lost, {"status": "unknown", "usage": {}, "error": "timeout",
                                                    "refused": False})
        budget = (await group(lifecycle, gid))["planning_budget"]
        assert (budget["attempts"], budget["reserved_tokens"], budget["charged_tokens"]) == (2, 0, 1000)
        assert (await db.collection("model_calls").document(lost).get()).get("usage_unknown")
    asyncio.run(run())


def test_attempt_limit_blocks_once_and_resume_does_not_reset_budget():
    async def run():
        lifecycle, db, gid, draft, dispatcher, _, _ = await setup()
        op, _ = await dispatcher._claim(draft)
        await lifecycle.group_ref(gid).update({"planning_budget": {"attempts": 48, "reserved_tokens": 0,
                                                                "charged_tokens": 0, "active_seconds": 0}})
        purpose = dispatcher._model_purpose(draft, op, await group(lifecycle, gid), "synthesis")
        for _ in range(2):
            with pytest.raises(Conflict):
                await lifecycle.admit_model_attempt(purpose, {"reservation_tokens": 1000})
        assert (await group(lifecycle, gid))["state"] == "Blocked"
        events = [s.to_dict() for s in await lifecycle.group_ref(gid).collection("events").get()]
        assert sum(e.get("to_state") == "Blocked" for e in events) == 1
        with pytest.raises(Conflict):
            await lifecycle.resume(gid, "a")
    asyncio.run(run())


class ContextParticipant:
    def __init__(self, *, refused=False, uncertain=0, wrong_group=False):
        self.refused, self.uncertain, self.wrong_group = refused, uncertain, wrong_group
        self.sent = []

    async def send(self, agent, message, wait=False):
        self.sent.append(message)
        if self.uncertain:
            self.uncertain -= 1
            raise AgentUnavailable("uncertain send")
        answer = {"schema_version": "1", "message_id": "answer", "group_id": "other" if self.wrong_group else message["group_id"],
                  "type": "ContextAnswer", "correlation_id": message["message_id"], "item": "availability",
                  "busy": [], "grant_revision": 1, "context_revision": "0" * 16}
        return Task(id="context-task", context_id="context", status=TaskStatus(
                    state=TaskState.TASK_STATE_REJECTED if self.refused else TaskState.TASK_STATE_COMPLETED),
                    artifacts=[] if self.refused else [Artifact(artifact_id="answer", parts=[new_data_part(answer)])])


async def revising():
    result = await installed()
    lifecycle, db, gid, _, dispatcher, _, queued = result
    ops, queued[:] = list(queued), []
    verify = []
    for i, op in enumerate(ops):
        verify += await lifecycle.record_evaluation(op, evaluation(op, "objection" if i else "acceptable",
            reasons=[{"category": "hard_requirement", "field": "option"}] if i else []), "task", "context")
    await dispatcher.run(verify[0])
    return result


def with_ask():
    return strategy(base=1, preserve=["start", "end"], change=["option"],
        targets=[{"version": 1, "member": "b", "category": "hard_requirement", "field": "option"}],
        asks=[{"member": "b", "item": "availability", "field": None}], source="answered_busy",
        references=[{"source": "step", "id": "0"}])


def test_optional_ask_executes_saved_dependency_and_keeps_payload_after_uncertain_send():
    async def run():
        lifecycle, db, gid, _, dispatcher, model, queued = await revising()
        model.outputs += [with_ask(), {"action": "propose", "terms": terms(option="in_person"), "note": ""}]
        await dispatcher.run(queued.pop())
        ask_id = queued.pop()
        participant = ContextParticipant(uncertain=1)
        dispatcher.a2a = participant
        await db.collection("agents").document("rep-b").set({"id": "rep-b"})
        await dispatcher.run(ask_id)
        assert (await db.collection("outbox").document(ask_id).get()).get("status") == "pending"
        queued.clear()
        await dispatcher.run(ask_id)
        assert participant.sent[0] == participant.sent[1]
        [binding_id] = queued
        saved = (await lifecycle.group_ref(gid).collection("planner_context").document(ask_id).get()).to_dict()
        assert saved["status"] == "answered" and saved["busy"] == []
        assert saved["request_message_id"] == participant.sent[0]["message_id"]
        assert saved["a2a_task_id"] == "context-task" and saved["response_message_id"] == "answer"
        assert saved["source_step"] == "0" and saved["grant_revision"] == 1
        queued.clear()
        await dispatcher.run(binding_id)
        assert (await group(lifecycle, gid))["current_version"] == 2
        assert len(queued) == 2
        assert [p["purpose"] for p in model.purposes if p["purpose"] != "public_consistency"][-1] == "binding"
    asyncio.run(run())


@pytest.mark.parametrize("participant,status", [(ContextParticipant(refused=True), "refused"),
                                              (ContextParticipant(wrong_group=True), "unavailable")])
def test_refused_or_unmatched_answer_cannot_execute_dependent_binding(participant, status):
    async def run():
        lifecycle, db, gid, _, dispatcher, model, queued = await revising()
        model.outputs += [with_ask()]
        await dispatcher.run(queued.pop())
        ask_id = queued.pop()
        dispatcher.a2a = participant
        await db.collection("agents").document("rep-b").set({"id": "rep-b"})
        await dispatcher.run(ask_id)
        current = await group(lifecycle, gid)
        assert current["active_strategy_id"] is None and current["current_version"] == 1
        assert current["planning_trigger"]["status"] == status
        [replacement] = queued
        assert (await db.collection("outbox").document(replacement).get()).get("stage") == "synthesis"
        saved = (await lifecycle.group_ref(gid).collection("planner_context").document(ask_id).get()).to_dict()
        assert saved["status"] == status and "busy" not in saved
        assert len([p for p in model.purposes if p["purpose"] != "public_consistency"]) == 3
        if status == "refused":
            model.outputs += [strategy(base=1, preserve=["start", "end"], change=["option"], source="retain",
                targets=[{"version": 1, "member": "b", "category": "hard_requirement", "field": "option"}]),
                {"action": "propose", "terms": terms(option="in_person"), "note": ""}]
            queued.clear()
            await dispatcher.run(replacement)
            binding_id = queued.pop()
            await dispatcher.run(binding_id)
            assert (await group(lifecycle, gid))["current_version"] == 2
            assert len(participant.sent) == 1
            assert (await db.collection("outbox").document(binding_id).get()).get("status") == "done"
    asyncio.run(run())


def test_saved_strategy_and_pending_binding_resume_after_restart():
    async def run():
        lifecycle, db, gid, draft, dispatcher, model, queued = await setup([
            strategy(), {"action": "propose", "terms": terms(), "note": ""}])
        await dispatcher.run(draft)
        [binding_id] = queued
        saved = await group(lifecycle, gid)
        strategy_id = saved["active_strategy_id"]
        restarted = Dispatcher(db, Lifecycle(db), None, model)
        async def enqueue(op, delay):
            pass
        restarted.enqueue = enqueue
        await restarted.run(binding_id)
        current = await group(lifecycle, gid)
        assert current["state"] == "Evaluating" and current["current_version"] == 1
        assert current["active_strategy_id"] == strategy_id
        assert [p["purpose"] for p in model.purposes] == ["synthesis", "binding", "public_consistency"]
        assert len(await lifecycle.group_ref(gid).collection("strategies").get()) == 1
        assert len(await lifecycle.group_ref(gid).collection("public_checks").get()) == 1
    asyncio.run(run())


CHECK_PROSE = ("The declared scope must include all required participant purchases and paid services, regardless of "
               "who pays. No complete supported total is established.")


def scripted_check(model, status):
    """Make the public check answer with the given status about the plan."""
    async def complete_json(messages, schema, purpose):
        if purpose["purpose"] != "public_consistency":
            return await ScriptedModel.complete_json(model, messages, schema, purpose)
        return SimpleNamespace(text=json.dumps({
            "status": status, "field": "plan", "requirement_ids": ["goal"],
            "term_fields": ["plan"], "reason": CHECK_PROSE,
            "question": CHECK_PROSE if status == "uncertain" else "", "preference_only": False,
            "spending_assessment": spending_assessment(json.loads(messages[1]["content"])["proposed_terms"])}))
    model.complete_json = complete_json


def test_public_check_conflict_stops_with_a_templated_blocker_without_model_prose():
    async def run():
        from coordinator.app.views import group_view
        lifecycle, db, gid, draft, dispatcher, model, queued = await setup([
            strategy(), {"action": "propose", "terms": terms(), "note": ""},
            {"action": "propose", "terms": terms(), "note": ""}])
        scripted_check(model, "conflict")
        await dispatcher.run(draft)
        await dispatcher.run(queued.pop())
        stopped = await group(lifecycle, gid)
        text = "Couldn't confirm the plan for Review. Change the request to try again."
        assert (stopped["state"], stopped["blocker_kind"], stopped["blocker"]) == ("Blocked", "no_plan", text)
        view = await group_view(db, gid, {"id": "b"}, stopped, inspect=False)
        assert view["events"][-1]["text"] == text
        assert "declared scope" not in json.dumps(view, default=str)
    asyncio.run(run())


def test_an_uncertain_public_check_does_not_stop_the_plan_and_keeps_its_reason():
    async def run():
        lifecycle, db, gid, draft, dispatcher, model, queued = await setup([
            strategy(), {"action": "propose", "terms": terms(), "note": ""}])
        scripted_check(model, "uncertain")
        await dispatcher.run(draft)
        await dispatcher.run(queued.pop())
        assert (await group(lifecycle, gid))["state"] == "Evaluating"
        assert (await proposal(lifecycle, gid, 1))["terms"]["plan"] == terms()["plan"]
        [saved] = await lifecycle.group_ref(gid).collection("public_checks").get()
        assert saved.to_dict()["status"] == "uncertain" and saved.to_dict()["question"] == CHECK_PROSE
    asyncio.run(run())


@pytest.mark.parametrize("stage", ["synthesis", "binding"])
def test_invalid_model_response_stops_with_retry_preserving_request_strategy_and_budgets(stage):
    async def run():
        outputs = [strategy(), {}, {}] if stage == "binding" else [{}, {}]
        lifecycle, db, gid, draft, dispatcher, model, queued = await setup(outputs)
        budget = {"attempts": 7, "reserved_tokens": 200, "charged_tokens": 1000, "active_seconds": 3}
        await lifecycle.group_ref(gid).update({"planning_budget": budget, "asks_this_round": 1})
        await dispatcher.run(draft)
        strategy_id = None
        if stage == "binding":
            strategy_id = (await group(lifecycle, gid))["active_strategy_id"]
            await dispatcher.run(queued.pop())
        stopped = await group(lifecycle, gid)
        assert stopped["state"] == "Blocked" and stopped["blocker_kind"] == "planner"
        assert stopped["blocker"] == "Couldn't come up with a plan. Try again."
        assert stopped["current_version"] == 0 and stopped["request_revision"] == 1
        assert stopped.get("active_strategy_id") == strategy_id
        [retry] = await lifecycle.resume(gid, "a")
        resumed = await group(lifecycle, gid)
        assert resumed["round"] == 0 and resumed["asks_this_round"] == 1
        for key in ("attempts", "reserved_tokens", "charged_tokens"):
            assert resumed["planning_budget"][key] == budget[key]
        assert resumed["planning_budget"]["active_seconds"] >= budget["active_seconds"]
        assert resumed.get("active_strategy_id") == strategy_id
        op = (await db.collection("outbox").document(retry).get()).to_dict()
        assert op["stage"] == stage
        model.outputs += ([strategy()] if stage == "synthesis" else []) + [
            {"action": "propose", "terms": terms(), "note": ""}]
        queued.clear()
        await dispatcher.run(retry)
        if stage == "synthesis":
            await dispatcher.run(queued.pop())
        done = await group(lifecycle, gid)
        assert done["state"] == "Evaluating" and done["request_revision"] == 1
        assert len(await lifecycle.group_ref(gid).collection("strategies").get()) == 1
        assert done.get("strategy_replacements", 0) == 0
    asyncio.run(run())


def test_durable_active_deadline_blocks_after_downtime_and_fences_inflight_completion():
    async def run():
        lifecycle, db, gid, draft, dispatcher, _, _ = await setup()
        old, _ = await dispatcher._claim(draft)
        current = await group(lifecycle, gid)
        clock_id = current["planning_deadline_id"]
        await lifecycle.group_ref(gid).update({"planning_active_since": now() - timedelta(seconds=1801)})
        await db.collection("outbox").document(clock_id).update({"not_before": now() - timedelta(seconds=1)})
        restarted = Dispatcher(db, lifecycle, None, ScriptedModel([]))
        restarted.enqueue = dispatcher.enqueue
        await restarted.run(clock_id)
        assert (await group(lifecycle, gid))["state"] == "Blocked"
        assert await lifecycle.record_strategy(draft, strategy(), old["claim_generation"]) == []
        assert len(await lifecycle.group_ref(gid).collection("strategies").get()) == 0
        assert (await group(lifecycle, gid))["planning_budget"]["active_seconds"] >= 1800
        assert (await group(lifecycle, gid))["planning_active_since"] is None
    asyncio.run(run())
