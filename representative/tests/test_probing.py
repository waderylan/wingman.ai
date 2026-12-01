"""Probing limits, context projections, and refusals at the A2A boundary (no model is involved)."""

import asyncio
import json
from datetime import datetime

import httpx
from a2a.client import A2ACardResolver, ClientConfig, create_client
from a2a.helpers import get_data_parts, new_data_part
from a2a.types import Message, Role, SendMessageConfiguration, SendMessageRequest, TaskState

from representative.a2a_adapter.server import build_a2a_app
from representative.a2a_adapter.worker import CoordinationWorker
from representative.disclosure import probing
from representative.disclosure.gate import release_context
from representative.disclosure.probing import RequestLedger
from representative.tests.test_worker import FIELDS, OPTIONS, ROOT, ScriptedModel, request
from representative.tools.persona_files import PersonaFiles

GRANT = {"revision": 1, "operations": ["verdict", "reason_categories", "availability", "limit:option"],
         "revoked": False, "domain": "plan"}


def context(item: str, field: str | None = None, **window) -> dict:
    message = {"schema_version": "1", "message_id": "q1", "group_id": "g1", "type": "RequestContext",
               "correlation_id": "q1", "item": item, **window}
    return {**message, "field": field} if field else message


def evaluate(cost) -> dict:
    return {**request("pine-hollow"), "type": "EvaluateProposal",
            "terms": {**OPTIONS["pine-hollow"], "cost_per_person_usd": cost}}


def test_context_items_outside_the_grant_are_refused_however_they_are_spelled(tmp_path):
    ledger = RequestLedger(tmp_path / "requests.sqlite")
    assert ledger.refusal(context("limit", "option"), GRANT) is None
    for field in ("cost_per_person_usd", "COST_PER_PERSON_USD", "cost", "option "):
        assert ledger.refusal(context("limit", field), GRANT) == probing.NOT_PERMITTED
    assert ledger.refusal(context("availability"), {**GRANT, "operations": ["verdict"]}) == probing.NOT_PERMITTED
    assert ledger.refusal(context("availability"), {**GRANT, "revoked": True}) == probing.NO_GRANT


def test_repeated_refused_context_requests_lock_out_the_group(tmp_path):
    ledger = RequestLedger(tmp_path / "requests.sqlite")
    for _ in range(probing.MAX_REFUSED_CONTEXT):
        ledger.record(context("limit", "cost_per_person_usd"), "refused", probing.NOT_PERMITTED)
    assert ledger.refusal(context("limit", "option"), GRANT) == probing.LOCKED
    other_group = {**context("limit", "option"), "group_id": "g2"}
    assert ledger.refusal(other_group, GRANT) is None
    reopened = RequestLedger(tmp_path / "requests.sqlite")  # the limit survives a restart
    assert reopened.refusal(context("availability"), GRANT) == probing.LOCKED
    assert [r["asked"] for r in reopened.refused()] == ["limit:cost_per_person_usd"] * 3
    assert reopened.locked_groups() == ["g1"]

    # The owner resets the lockout: permitted items are answered again, earlier refusals stay listed,
    # and three new refusals lock the group again.
    reopened.reset_lockout("g1")
    assert reopened.locked_groups() == [] and reopened.refusal(context("availability"), GRANT) is None
    assert reopened.refusal(context("limit", "cost_per_person_usd"), GRANT) == probing.NOT_PERMITTED
    assert len(reopened.refused()) == 3
    for _ in range(probing.MAX_REFUSED_CONTEXT):
        reopened.record(context("limit", "cost_per_person_usd"), "refused", probing.NOT_PERMITTED)
    assert reopened.refusal(context("availability"), GRANT) == probing.LOCKED


def test_request_rate_is_bounded_per_group(tmp_path):
    ledger = RequestLedger(tmp_path / "requests.sqlite")
    for _ in range(probing.MAX_REQUESTS_PER_HOUR):
        ledger.record(context("limit", "option"), "released")
    assert ledger.refusal(evaluate(380), GRANT) == probing.RATE_LIMITED


def test_proposals_varying_one_number_cannot_narrow_a_threshold_far(tmp_path):
    ledger = RequestLedger(tmp_path / "requests.sqlite")
    for cost in (380, 390, 350):
        assert ledger.refusal(evaluate(cost), GRANT) is None
        ledger.record(evaluate(cost), "released", fingerprint="f")
    assert ledger.refusal(evaluate(310), GRANT) == probing.NUMERIC_PROBE.format(field="cost_per_person_usd")
    assert ledger.refusal(evaluate(350), GRANT) is None  # the same terms again (a freshness check) are allowed
    assert ledger.refusal({**evaluate(310), "terms": OPTIONS["cedar-lake"]}, GRANT) is None
    assert ledger.last_evaluation("g1")["terms"]["cost_per_person_usd"] == 350


def test_availability_is_busy_intervals_without_titles_and_limit_is_only_declared_hard_limits():
    source = PersonaFiles(ROOT / "data" / "personas" / "bob")
    terms = OPTIONS["cedar-lake"]
    answer = release_context(context("availability", window_start=terms["start"], window_end=terms["end"]),
                             GRANT, source)
    events = [e for e in source.events_between(datetime.fromisoformat(terms["start"]),
                                                 datetime.fromisoformat(terms["end"])) if not e["tentative"]]
    assert answer["busy"] and len(answer["busy"]) <= len(events)
    assert all(e["summary"] not in json.dumps(answer) for e in events)
    assert set(answer) == {"schema_version", "message_id", "group_id", "type", "correlation_id", "item", "busy",
                           "grant_revision", "context_revision"}
    limit = release_context(context("limit", "option"), GRANT, source)
    assert limit["limits"] == []  # Conditional rules are not published as unconditional limits.
    assert release_context(context("limit", "cost_per_person_usd"), GRANT, source)["limits"] == []  # soft only


async def send(app, payload: dict):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://rep.test",
                                 headers={"Authorization": "Bearer token"}) as http:
        card = await A2ACardResolver(http, "http://rep.test").get_agent_card()
        async with await create_client(card, client_config=ClientConfig(streaming=False, httpx_client=http)) as client:
            message = Message(role=Role.ROLE_USER, message_id=payload["message_id"], parts=[new_data_part(payload)])
            async for event in client.send_message(SendMessageRequest(
                    message=message, configuration=SendMessageConfiguration(return_immediately=False))):
                if event.HasField("task"):
                    return event.task


def test_blocked_and_malformed_requests_are_refused_at_the_a2a_boundary_without_a_model(tmp_path):
    grants = tmp_path / "grants.json"
    grants.write_text(json.dumps({"g1": GRANT}))
    source = PersonaFiles(ROOT / "data" / "personas" / "alice")
    model = ScriptedModel([])  # any model call would fail: no turns are scripted
    ledger = RequestLedger(tmp_path / "requests.sqlite")
    app = build_a2a_app("Alice", True, "http://rep.test", CoordinationWorker(source, model), grants, ledger, "token")

    async def scenario():
        refused = await send(app, context("limit", "cost_per_person_usd"))
        malformed = await send(app, {**context("availability"), "item": "event_details"})
        answered = await send(app, {**context("limit", "option"), "message_id": "q2"})
        wrong_type = await send(app, {**evaluate(350), "schema_version": "1", "correlation_id": "m3",
                                     "message_id": "m3", "domain": "dinner"})
        return refused, malformed, answered, wrong_type

    refused, malformed, answered, wrong_type = asyncio.run(scenario())
    assert refused.status.state == TaskState.TASK_STATE_REJECTED and not refused.artifacts
    assert probing.NOT_PERMITTED in refused.status.message.parts[0].text
    assert malformed.status.state == TaskState.TASK_STATE_REJECTED and "invalid request" in \
        malformed.status.message.parts[0].text
    assert answered.status.state == TaskState.TASK_STATE_COMPLETED
    assert get_data_parts(answered.artifacts[0].parts)[0]["limits"] == []
    assert wrong_type.status.state == TaskState.TASK_STATE_REJECTED and not wrong_type.artifacts
    assert "group type does not match" in wrong_type.status.message.parts[0].text
    assert [r["asked"] for r in ledger.refused()] == ["evaluate version 1", "limit:cost_per_person_usd"]


class Coordinator:
    def __init__(self):
        self.up, self.received = False, []

    async def context_changed(self, message):
        if not self.up:
            raise httpx.ConnectError("coordinator down")
        self.received.append(message)
        return {"reevaluating": True, "asked_to_reopen": False, "group_title": "Trip", "detail": "re-evaluating"}


def test_simultaneous_numeric_probes_cannot_bypass_the_limit(tmp_path):
    grants = tmp_path / "grants.json"
    grants.write_text(json.dumps({"g1": GRANT}))
    source = PersonaFiles(ROOT / "data" / "personas" / "alice")

    class SlowWorker(CoordinationWorker):
        async def evaluate(self, request):
            await asyncio.sleep(0.01)
            return {"verdict": "acceptable", "reasons": []}

    app = build_a2a_app("Alice", True, "http://rep.test", SlowWorker(source, None), grants,
                        RequestLedger(tmp_path / "requests.sqlite"), "token")

    async def scenario():
        return await asyncio.gather(*(send(app, {**evaluate(cost), "schema_version": "1",
                                                 "message_id": f"m{i}", "correlation_id": f"m{i}"})
                                      for i, cost in enumerate((390, 350, 310, 270))))

    tasks = asyncio.run(scenario())
    assert sum(t.status.state == TaskState.TASK_STATE_COMPLETED for t in tasks) == 3
    assert sum(t.status.state == TaskState.TASK_STATE_REJECTED for t in tasks) == 1


def test_disclosure_uses_the_grant_after_evaluation_finishes(tmp_path):
    grants = tmp_path / "grants.json"
    grants.write_text(json.dumps({"g1": GRANT}))
    source = PersonaFiles(ROOT / "data" / "personas" / "alice")

    class NarrowingWorker(CoordinationWorker):
        async def evaluate(self, request):
            grants.write_text(json.dumps({"g1": {**GRANT, "revision": 2, "operations": ["verdict"]}}))
            await asyncio.sleep(0)
            return {"verdict": "objection", "reasons": [{"category": "hard_requirement",
                                                         "field": "cost_per_person_usd"}]}

    app = build_a2a_app("Alice", True, "http://rep.test", NarrowingWorker(source, None), grants,
                        RequestLedger(tmp_path / "requests.sqlite"), "token")
    task = asyncio.run(send(app, {**evaluate(350), "schema_version": "1", "correlation_id": "m1"}))
    answer = get_data_parts(task.artifacts[0].parts)[0]
    assert answer["grant_revision"] == 2 and answer["reasons"] == []


def test_missing_renamed_or_mistyped_terms_are_refused_before_the_model(tmp_path):
    grants = tmp_path / "grants.json"
    grants.write_text(json.dumps({"g1": GRANT}))
    source = PersonaFiles(ROOT / "data" / "personas" / "alice")
    app = build_a2a_app("Alice", True, "http://rep.test", CoordinationWorker(source, ScriptedModel([])), grants,
                        RequestLedger(tmp_path / "requests.sqlite"), "token")

    async def scenario():
        base = {**evaluate(999), "schema_version": "1", "correlation_id": "m1"}
        omitted = {k: v for k, v in base["terms"].items() if k != "cost_per_person_usd"}
        cases = [
            {**base, "terms": omitted},
            {**base, "fields": [f for f in FIELDS if f["name"] != "cost_per_person_usd"],
             "terms": {**omitted, "total_cost_per_person_usd": 999}},
            {**base, "terms": {**base["terms"], "cost_per_person_usd": "999"}},
            {k: v for k, v in base.items() if k != "domain"},
        ]
        for i, payload in enumerate(cases):
            task = await send(app, {**payload, "message_id": f"malformed-{i}"})
            assert task.status.state == TaskState.TASK_STATE_REJECTED and not task.artifacts

    asyncio.run(scenario())


def test_scoped_rule_changes_recheck_conservatively_and_unsent_notices_are_kept(tmp_path):
    from representative.agent.context_changes import ContextChanges
    from representative.tests.test_worker import DOMAINS, PersonaCalendar
    from representative.tools import preferences
    from representative.tools.personal_context import NextcloudContext

    prefs = tmp_path / "preferences.json"
    prefs.write_text(json.dumps({"revision": 1, "preferences": json.loads(
        (ROOT / "data" / "personas" / "alice" / "preferences.json").read_text())}))
    profile = json.loads((ROOT / "data" / "personas" / "alice" / "profile.json").read_text())
    worker = CoordinationWorker(NextcloudContext(profile, PersonaCalendar("alice"), prefs), None)
    ledger = RequestLedger(tmp_path / "requests.sqlite")
    pine = {**request("pine-hollow"), "type": "EvaluateProposal"}
    ledger.record(pine, "released", fingerprint=worker.inputs_fingerprint(pine))
    grants = tmp_path / "grants.json"
    grants.write_text(json.dumps({"g1": GRANT}))
    coordinator = Coordinator()
    notices = ContextChanges(worker, ledger, grants, coordinator, tmp_path / "pending.json")

    def set_cap(value, kind="hard"):
        cap = {**preferences.current(preferences.load(prefs), "trip-budget-cap"), "value": value, "kind": kind}
        preferences.save(prefs, cap, preferences.load(prefs)["revision"], DOMAINS)

    set_cap(390)  # Scope interpretation is bound to the complete private rule.
    assert asyncio.run(notices.context_changed()) == ["Not sent yet"]
    set_cap(300)
    lines = asyncio.run(notices.context_changed())
    assert lines[0] == "Not sent yet" and json.loads((tmp_path / "pending.json").read_text())["g1"]["proposal_id"] == "g1-v1"
    coordinator.up = True
    assert asyncio.run(notices.send_pending()) == ["Trip · re-checking"]
    assert coordinator.received[0]["type"] == "ContextChanged" and "trip-budget-cap" not in json.dumps(
        coordinator.received)
    assert json.loads((tmp_path / "pending.json").read_text()) == {}

