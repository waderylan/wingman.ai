"""Partial financial terms permit participant checks while exact approval remains blocked."""

import asyncio
import json
import os
from types import SimpleNamespace

import pytest

from coordinator.app.conversation import compile_correction
from coordinator.app.lifecycle import Lifecycle
from coordinator.app.lifecycle_rules import Conflict
from coordinator.app.outbox import Dispatcher
from coordinator.tests.groups import SHARES, decide, evaluation, group, new_store, request, terms
from coordinator.tests.test_planning import strategy
from schemas.proposals import domains


@pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs Firestore emulator")
def test_uncertain_public_price_check_saves_short_answer_context_without_approving():
    async def run():
        lifecycle, db = await new_store()
        activity = "Learn basic map reading"
        public_request = request(activity=activity, options=[], cost_per_person_usd=None,
                                 spending_scope="spending_required")
        partial_terms = terms(activity=activity, cost_per_person_usd=None,
                              plan="Attend the map-reading workshop; its required admission price is unknown.")
        partial_terms.pop("option")
        question = "What is the total required workshop cost per person?"

        class PublicCheckModel:
            def __init__(self):
                self.outputs = [strategy(), {"action": "propose", "terms": partial_terms, "note": ""}]
                self.uncertain = True

            async def complete_json(self, messages, schema, purpose):
                if purpose["purpose"] == "public_consistency":
                    result = {"status": "uncertain", "field": "cost_per_person_usd",
                              "requirement_ids": ["value:spending_scope"],
                              "term_fields": ["cost_per_person_usd"],
                              "reason": "The required admission price is unknown.", "question": question}
                    if not self.uncertain:
                        result = {"status": "consistent", "field": None, "requirement_ids": [],
                                  "term_fields": [], "reason": "", "question": ""}
                    from coordinator.tests.groups import spending_assessment
                    result["preference_only"] = False
                    result["spending_assessment"] = spending_assessment(json.loads(messages[1]["content"])["proposed_terms"])
                else:
                    result = self.outputs.pop(0)
                return SimpleNamespace(text=json.dumps(result))

        gid, _ = await lifecycle.create({"id": "a", "name": "A", "agent_id": "rep-a"}, public_request,
            domains()["plan"], [{"id": "b", "name": "B", "agent_id": "rep-b"}])
        await lifecycle.join(gid, "a", SHARES)
        [draft_id] = await lifecycle.join(gid, "b", SHARES)
        model = PublicCheckModel()
        dispatcher = Dispatcher(db, lifecycle, None, model)
        queued = []

        async def enqueue(op, delay):
            if ".clock" not in op:
                queued.append(op)

        dispatcher.enqueue = enqueue
        await dispatcher.run(draft_id)
        [binding_id] = queued
        queued.clear()
        await dispatcher.run(binding_id)
        partial = await group(lifecycle, gid)
        assert partial["state"] == "Evaluating" and partial["unknown_fields"] == ["cost_per_person_usd"]
        assert partial["current_proposal_id"] == f"{gid}-v1" and partial["current_version"] == 1
        assert len(await lifecycle.group_ref(gid).collection("proposals").get()) == 1
        checks = [saved.to_dict() for saved in await lifecycle.group_ref(gid).collection("public_checks").get()]
        assert len(checks) == 1 and checks[0]["status"] == "uncertain" and checks[0]["question"] == question

        verification = []
        assert len(queued) == 2
        for operation in queued:
            verification += await lifecycle.record_evaluation(operation, evaluation(operation, "unknown",
                reasons=[{"category": "missing_information", "field": "cost_per_person_usd"}]),
                "simulated-task", "simulated-context")
        queued.clear()
        assert len(verification) == 1
        await dispatcher.run(verification[0])
        stopped = await group(lifecycle, gid)
        assert stopped["state"] == "Blocked" and stopped["blocker_kind"] == "information"
        assert "no cost per person yet" in stopped["blocker"]
        assert stopped["unknown_fields"] == ["cost_per_person_usd"]

        restarted = Lifecycle(db)
        saved_group = await group(restarted, gid)
        candidate, errors = compile_correction({"group": saved_group, "proposals": [], "conversation": []},
            "a", "20", {"values": {"cost_per_person_usd": 20}, "details": saved_group["request"]["details"]})
        assert errors == [] and candidate["values"]["cost_per_person_usd"] == 20
        assert (await group(restarted, gid))["request"]["values"]["cost_per_person_usd"] is None
        with pytest.raises(Conflict, match="cost isn't known yet"):
            await decide(restarted, gid, "a", 1)
        assert await restarted.group_ref(gid).collection("decisions").get() == []

        [revised_draft] = await restarted.retry(gid, "a", candidate, saved_group["request_revision"],
                                                saved_group.get("research_revision", 0))
        known_terms = {**partial_terms, "cost_per_person_usd": 20,
                       "plan": "Attend the map-reading workshop; the owner supplies a $20 total per person."}
        model.uncertain = False
        model.outputs += [strategy(), {"action": "propose", "terms": known_terms, "note": ""}]
        resumed = Dispatcher(db, restarted, None, model)
        resumed.enqueue = enqueue
        await resumed.run(revised_draft)
        await resumed.run(queued.pop())
        installed = await group(restarted, gid)
        assert installed["state"] == "Evaluating" and installed["unknown_fields"] == []
        assert installed["request_revision"] == 2
        assert await restarted.group_ref(gid).collection("decisions").get() == []

        verification = []
        for operation in queued:
            verification += await restarted.record_evaluation(operation, evaluation(operation), "simulated-task", "simulated-context")
        queued.clear()
        assert len(verification) == 1
        await resumed.run(verification[0])
        assert (await group(restarted, gid))["state"] == "AwaitingOwners"
        assert await restarted.group_ref(gid).collection("decisions").get() == []
        await decide(restarted, gid, "a", 2)
        assert (await group(restarted, gid))["state"] == "AwaitingOwners"
        assert len(await restarted.group_ref(gid).collection("decisions").get()) == 1

    asyncio.run(run())
