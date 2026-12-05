import asyncio
from datetime import datetime, timezone
import os

import pytest

from coordinator.app.lifecycle import Lifecycle
from coordinator.app.lifecycle_rules import Conflict
from coordinator.app.proposals import domains
from coordinator.app.outbox import Dispatcher
from coordinator.tests.groups import SHARES, group, new_store, request

pytestmark = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs Firestore emulator")


def test_research_completion_survives_restart_is_idempotent_and_rejects_withdrawn_work():
    async def run():
        lifecycle, db = await new_store()
        rq = request()
        rq.update(web_search=True, research={"sources": []})
        gid, _ = await lifecycle.create({"id": "a", "name": "A", "agent_id": "rep-a"}, rq,
            domains()["plan"], [{"id": "b", "name": "B", "agent_id": "rep-b"}])
        await lifecycle.join(gid, "a", SHARES)
        [op] = await lifecycle.join(gid, "b", SHARES)
        result = {"status": "complete", "choices": [], "question": "", "errors": [], "sources": [{
            "candidate": "Statistics resource", "url": "https://example.org/stats", "title": "Statistics resource",
            "quote": "Statistics resource", "price": None, "price_quote": "",
            "retrieved_at": datetime.now(timezone.utc).isoformat()}]}
        first = await lifecycle.record_research(op, 0, "search-one", result)
        restarted = Lifecycle(db)
        again = await restarted.record_research(op, 0, "search-one", result)
        assert first == again
        assert len(again["request"]["research"]["sources"]) == 1
        events = [event.to_dict() for event in await lifecycle.group_ref(gid).collection("events").get()]
        assert [event["sources"] for event in events if event["kind"] == "research"] == [result["sources"]]
        assert again["request"]["values"] == rq["values"]
        await restarted.withdraw(gid, "b")
        with pytest.raises(Conflict):
            await restarted.record_research(op, 0, "late-search", result)
        assert len((await group(restarted, gid))["request"]["research"]["sources"]) == 1
    asyncio.run(run())


def test_missing_local_area_stops_with_a_fixed_blocker_without_mcp_or_retries_and_reviewed_update_continues(monkeypatch):
    import json
    from types import SimpleNamespace

    from coordinator.tests.test_planning import strategy
    from coordinator.tests.test_web_search import mock_mcp

    async def run():
        lifecycle, db = await new_store()
        rq = request(activity="Have a picnic", options=[], cost_per_person_usd=None)
        rq.update(web_search=True, research={"sources": []})
        question = "Which city or neighborhood should I search for picnic tables?"
        dispatched = []

        async def initialize():
            pass

        async def call_tool(tool, arguments):
            dispatched.append(tool)
            return SimpleNamespace(isError=False, structuredContent={"results": [{"url": "https://example.org/commons",
                "title": "North Commons", "content": "North Commons has public picnic tables."}]})

        mock_mcp(monkeypatch, initialize, call_tool)

        class Model:
            def __init__(self):
                self.purposes = []

            async def complete_json(self, messages, schema, purpose):
                self.purposes.append(purpose["purpose"])
                if purpose["purpose"] == "synthesis":
                    output = strategy()
                elif "query" in schema["properties"]:
                    criteria = json.loads(messages[1]["content"])
                    output = {"query": "public picnic tables Pasadena"} if criteria.get("area") else {"question": question}
                else:
                    source = json.loads(messages[1]["content"])["sources"][0]
                    output = {"options": [{"name": "North Commons", "url": source["url"],
                        "passage_id": source["passages"][-1]["id"], "price": None, "price_passage_id": None}], "question": ""}
                return SimpleNamespace(text=json.dumps(output))

        gid, _ = await lifecycle.create({"id": "a", "name": "A", "agent_id": "rep-a"}, rq,
            domains()["plan"], [{"id": "b", "name": "B", "agent_id": "rep-b"}])
        await lifecycle.join(gid, "a", SHARES)
        [draft_id] = await lifecycle.join(gid, "b", SHARES)
        model = Model()
        dispatcher = Dispatcher(db, lifecycle, None, model)
        queued = []

        async def enqueue(op, delay):
            if ".clock" not in op:
                queued.append(op)

        dispatcher.enqueue = enqueue
        await dispatcher.run(draft_id)
        stopped = await group(lifecycle, gid)
        assert stopped["state"] == "Blocked" and question not in stopped["blocker"]
        assert stopped["blocker"] == "Couldn't find options for Review. Change the request to try again."
        assert (await db.collection("outbox").document(draft_id).get()).get("status") == "done"
        assert not stopped.get("research_keys") and queued == []
        assert dispatched == [] and model.purposes == ["research"]
        assert await lifecycle.group_ref(gid).collection("research").get() == []
        await dispatcher.run(draft_id)
        assert model.purposes == ["research"] and dispatched == []

        corrected = {**rq, "values": {**rq["values"], "area": "Pasadena"}}
        [retry] = await lifecycle.retry(gid, "a", corrected, stopped["request_revision"], stopped.get("research_revision", 0))
        await dispatcher.run(retry)
        continued = await group(lifecycle, gid)
        assert continued["state"] == "Revising" and continued["request_revision"] == 2
        assert continued["request"]["values"]["options"] == [{"value": "North Commons", "price": None}]
        assert dispatched == ["tavily_search", "tavily_extract"] and queued

    asyncio.run(run())


@pytest.mark.parametrize("status", ["complete", "partial"])
def test_restart_after_discovery_before_strategy_reuses_completed_research(monkeypatch, status):
    from coordinator.app import planning_work

    async def run():
        lifecycle, db = await new_store()
        rq = request(options=[], cost_per_person_usd=None)
        rq.update(web_search=True, research={"sources": []})
        gid, _ = await lifecycle.create({"id": "a", "name": "A", "agent_id": "rep-a"}, rq,
            domains()["plan"], [{"id": "b", "name": "B", "agent_id": "rep-b"}])
        await lifecycle.join(gid, "a", SHARES)
        [op_id] = await lifecycle.join(gid, "b", SHARES)
        dispatched = []

        async def discover(search, domain, current, complete_json):
            dispatched.append(current)
            return {"status": status, "choices": [{"value": "Found Resource", "price": None}],
                "question": "", "errors": [{"tool": "tavily_extract", "reason": "An optional page could not be checked"}] if status == "partial" else [],
                "sources": [{"candidate": "Found Resource",
                    "url": "https://example.org/resource", "title": "Found Resource", "quote": "Found Resource exists.",
                    "price": None, "price_quote": "", "retrieved_at": datetime.now(timezone.utc).isoformat()}]}

        monkeypatch.setattr(planning_work, "discover_options", discover)
        dispatcher = Dispatcher(db, lifecycle, None, None)
        op = (await db.collection("outbox").document(op_id).get()).to_dict()
        completed = await dispatcher._research(op_id, await group(lifecycle, gid), op)
        assert completed["request"]["values"]["options"] == [{"value": "Found Resource", "price": None}]
        assert len(completed["research_keys"]) == 1 and len(dispatched) == 1
        assert await lifecycle.group_ref(gid).collection("strategies").get() == []

        restarted = Dispatcher(db, Lifecycle(db), None, None)
        reused = await restarted._research(op_id, await group(restarted.lifecycle, gid), op)
        assert reused == completed and len(dispatched) == 1
        [record] = await restarted.lifecycle.group_ref(gid).collection("research").get()
        assert record.get("status") == status
        assert bool(record.get("errors")) == (status == "partial")
        assert await restarted.lifecycle.group_ref(gid).collection("strategies").get() == []

    asyncio.run(run())
