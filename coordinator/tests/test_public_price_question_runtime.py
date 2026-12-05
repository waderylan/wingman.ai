"""A price the public check cannot confirm stays unknown; the plan is still proposed and can be approved."""

import asyncio
import json
import os
from types import SimpleNamespace

import pytest

from coordinator.app.lifecycle import Lifecycle
from coordinator.app.outbox import Dispatcher
from coordinator.tests.groups import SHARES, decide, evaluation, group, new_store, request, terms
from coordinator.tests.test_planning import strategy
from schemas.proposals import domains


@pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs Firestore emulator")
def test_uncertain_public_price_check_still_proposes_and_the_plan_can_be_approved():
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

            async def complete_json(self, messages, schema, purpose):
                if purpose["purpose"] == "public_consistency":
                    result = {"status": "uncertain", "field": "cost_per_person_usd",
                              "requirement_ids": ["value:spending_scope"],
                              "term_fields": ["cost_per_person_usd"],
                              "reason": "The required admission price is unknown.", "question": question}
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
        assert partial["state"] == "Evaluating" and partial["unknown_fields"] == []
        assert partial["current_proposal_id"] == f"{gid}-v1" and partial["current_version"] == 1
        assert len(await lifecycle.group_ref(gid).collection("proposals").get()) == 1
        checks = [saved.to_dict() for saved in await lifecycle.group_ref(gid).collection("public_checks").get()]
        assert len(checks) == 1 and checks[0]["status"] == "uncertain" and checks[0]["question"] == question

        verification = []
        assert len(queued) == 2
        for operation in queued:
            verification += await lifecycle.record_evaluation(operation, evaluation(operation),
                                                              "simulated-task", "simulated-context")
        queued.clear()
        assert len(verification) == 1
        await dispatcher.run(verification[0])
        restarted = Lifecycle(db)
        assert (await group(restarted, gid))["state"] == "AwaitingOwners"
        assert await restarted.group_ref(gid).collection("decisions").get() == []
        await decide(restarted, gid, "a", 1)
        assert len(await restarted.group_ref(gid).collection("decisions").get()) == 1

    asyncio.run(run())
