"""Transport retries reuse a released projection only while its authority and inputs remain current."""

import asyncio
import json

import pytest
from a2a.helpers import get_data_parts
from a2a.types import TaskState

from representative.a2a_adapter.server import build_a2a_app
from representative.disclosure.probing import RequestLedger
from representative.tests.test_probing import GRANT, context, evaluate, send


class Source:
    revision = "0123456789abcdef"
    offline = False

    def context_revision(self):
        return self.revision

    def preferences(self):
        if self.offline:
            raise RuntimeError("private source unavailable")
        return []


class Worker:
    def __init__(self):
        self.source = Source()
        self.calls = 0

    async def evaluate(self, request):
        self.calls += 1
        await asyncio.sleep(0)
        return {"verdict": "acceptable", "reasons": [], "trace": "PRIVATE MODEL TRACE",
                "_inputs_fingerprint": self.inputs_fingerprint(request)}

    def inputs_fingerprint(self, request):
        return self.source.revision

    def evaluation_finished(self, request, status):
        pass


def setup(tmp_path):
    grants = tmp_path / "grants.json"
    grants.write_text(json.dumps({"g1": GRANT, "g2": GRANT}))
    worker = Worker()
    ledger = RequestLedger(tmp_path / "requests.sqlite")
    return grants, worker, ledger, build_a2a_app("Alice", True, "http://rep.test", worker, grants, ledger, "token")


def proposal(**overrides):
    return {**evaluate(350), "schema_version": "1", "correlation_id": "m1", **overrides}


def answer(task):
    assert task.status.state == TaskState.TASK_STATE_COMPLETED
    return get_data_parts(task.artifacts[0].parts)[0]


def test_repeated_refusal_is_one_request_while_distinct_ids_still_lock_out(tmp_path):
    grants, worker, ledger, app = setup(tmp_path)
    payload = context("limit", "activity")
    for _ in range(3):
        task = asyncio.run(send(app, payload))
        assert task.status.state == TaskState.TASK_STATE_REJECTED
    assert not ledger.locked("g1")
    assert len(ledger.refused()) == 1
    reopened = RequestLedger(tmp_path / "requests.sqlite")
    restarted = build_a2a_app("Alice", True, "http://rep.test", Worker(), grants, reopened, "token")
    assert asyncio.run(send(restarted, payload)).status.state == TaskState.TASK_STATE_REJECTED
    assert len(reopened.refused()) == 1
    changed = {**payload, "field": "option"}
    assert asyncio.run(send(restarted, changed)).status.state == TaskState.TASK_STATE_REJECTED
    assert len(reopened.refused()) == 1
    for index in (2, 3):
        assert asyncio.run(send(restarted, {**payload, "message_id": f"q{index}"})).status.state == TaskState.TASK_STATE_REJECTED
    assert reopened.locked("g1")
    assert len(reopened.refused()) == 3
    assert worker.calls == 0


def test_concurrent_retries_and_restart_preserve_one_released_answer_and_count(tmp_path):
    grants, worker, ledger, app = setup(tmp_path)

    async def scenario():
        return await asyncio.gather(send(app, proposal()), send(app, proposal()))

    first, duplicate = asyncio.run(scenario())
    assert answer(first) == answer(duplicate)
    assert worker.calls == 1
    reopened = RequestLedger(tmp_path / "requests.sqlite")
    restarted_worker = Worker()
    restarted = build_a2a_app("Alice", True, "http://rep.test", restarted_worker, grants, reopened, "token")
    assert answer(asyncio.run(send(restarted, proposal()))) == answer(first)
    assert restarted_worker.calls == 0
    assert ledger.db.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 1
    saved = ledger.db.execute("SELECT answer FROM released_answers").fetchone()[0]
    assert "PRIVATE MODEL TRACE" not in saved
    assert ledger.last_evaluation("g1")["fingerprint"] == "0123456789abcdef"


@pytest.mark.parametrize("grant", [None, {**GRANT, "revoked": True},
                                      {**GRANT, "pending_operations": ["verdict"]},
                                      {**GRANT, "operations": []}, {**GRANT, "domain": "dinner"},
                                      {**GRANT, "revision": 2}])
def test_current_sharing_wins_over_cached_evaluation(tmp_path, grant):
    grants, worker, ledger, app = setup(tmp_path)
    answer(asyncio.run(send(app, proposal())))
    grants.write_text(json.dumps({"g1": grant} if grant else {}))
    retry = asyncio.run(send(app, proposal()))
    assert retry.status.state in (TaskState.TASK_STATE_REJECTED, TaskState.TASK_STATE_FAILED)
    assert not retry.artifacts and worker.calls == 1


@pytest.mark.parametrize("payload", [proposal(terms={**evaluate(350)["terms"], "cost_per_person_usd": 351}),
                                        proposal(group_id="g2")])
def test_same_message_id_cannot_change_payload_or_group(tmp_path, payload):
    _, worker, ledger, app = setup(tmp_path)
    answer(asyncio.run(send(app, proposal())))
    task = asyncio.run(send(app, payload))
    assert task.status.state == TaskState.TASK_STATE_REJECTED and not task.artifacts
    assert "different request" in task.status.message.parts[0].text
    assert worker.calls == 1


@pytest.mark.parametrize("payload", [proposal(), context("limit", "option")])
def test_changed_context_fails_old_message_but_allows_fresh_work(tmp_path, payload):
    _, worker, ledger, app = setup(tmp_path)
    first = answer(asyncio.run(send(app, payload)))
    assert answer(asyncio.run(send(app, payload))) == first
    worker.source.revision = "fedcba9876543210"
    stale = asyncio.run(send(app, payload))
    assert stale.status.state == TaskState.TASK_STATE_FAILED and not stale.artifacts
    fresh = answer(asyncio.run(send(app, {**payload, "message_id": "new-message"})))
    assert fresh["context_revision"] == "fedcba9876543210"
    assert ledger.db.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 2


def test_transient_failure_does_not_cache_or_consume_disclosure_count(tmp_path):
    _, worker, ledger, app = setup(tmp_path)
    worker.source.offline = True
    payload = context("limit", "option")
    failed = asyncio.run(send(app, payload))
    assert failed.status.state == TaskState.TASK_STATE_FAILED
    assert ledger.db.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 0
    worker.source.offline = False
    answer(asyncio.run(send(app, payload)))
    assert ledger.db.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 1


def test_replay_does_not_spend_another_rate_limit_slot(tmp_path):
    _, worker, ledger, app = setup(tmp_path)
    first = answer(asyncio.run(send(app, proposal())))
    for _ in range(29):
        ledger.record(proposal(message_id="other"), "released")
    assert answer(asyncio.run(send(app, proposal()))) == first
    assert worker.calls == 1


def test_plan_agreed_completes_without_evaluating_or_using_the_probing_allowance(tmp_path):
    grants, worker, ledger, app = setup(tmp_path)
    proposal_request = proposal()
    notice = {key: proposal_request[key] for key in ("group_id", "proposal_id", "proposal_version", "fields", "terms")}
    notice.update(schema_version="1", message_id="n1", correlation_id="n1", type="PlanAgreed", title="Dinner")
    task = asyncio.run(send(app, notice))
    assert task.status.state == TaskState.TASK_STATE_COMPLETED and not task.artifacts
    assert worker.calls == 0
    assert ledger.db.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 0
