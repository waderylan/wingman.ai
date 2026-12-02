"""Queued ContextChanged notices are sent a few at a time and leave the queue as each one is delivered."""

import asyncio
import json
import time

import httpx

from representative.agent.context_changes import NOTICES_AT_ONCE, PendingNotices, context_changed


class SlowCoordinator:
    def __init__(self, seconds=0.1, down=()):
        self.seconds, self.down = seconds, set(down)
        self.running = self.most_at_once = 0

    async def context_changed(self, message):
        self.running += 1
        self.most_at_once = max(self.most_at_once, self.running)
        try:
            await asyncio.sleep(self.seconds)
            if message["group_id"] in self.down:
                raise httpx.ConnectError("coordinator unreachable")
            return {"reevaluating": True, "group_title": message["group_id"].title()}
        finally:
            self.running -= 1


def queue(tmp_path, groups):
    path = tmp_path / "pending.json"
    path.write_text(json.dumps({g: context_changed(g, "p1", "rev") for g in groups}))
    return path


def test_notices_go_out_concurrently_with_lines_in_queue_order(tmp_path):
    groups = [f"group-{i}" for i in range(8)]
    coordinator = SlowCoordinator()
    notices = PendingNotices(coordinator, queue(tmp_path, groups))
    started = time.monotonic()
    lines = asyncio.run(notices.send_pending())
    elapsed = time.monotonic() - started
    assert lines == [f"Group-{i} · re-checking" for i in range(8)]
    assert coordinator.most_at_once == NOTICES_AT_ONCE and elapsed < 0.5  # one after another would take 0.8 s
    assert json.loads(notices.pending_path.read_text()) == {}


def test_an_undelivered_notice_stays_queued_while_the_others_leave(tmp_path):
    coordinator = SlowCoordinator(0.01, down={"group-1"})
    notices = PendingNotices(coordinator, queue(tmp_path, ["group-0", "group-1", "group-2"]))
    lines = asyncio.run(notices.send_pending())
    assert lines == ["Group-0 · re-checking", "Not sent yet", "Group-2 · re-checking"]
    assert list(json.loads(notices.pending_path.read_text())) == ["group-1"]
