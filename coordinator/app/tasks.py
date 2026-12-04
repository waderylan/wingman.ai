"""Task queues that run outbox dispatches: Cloud Tasks in the cloud, an in-process queue locally.

Both call the same handler and both retry a handler that raises, with backoff. Neither is
the record of pending work: the outbox in Firestore is, and `Dispatcher.sweep()` rebuilds
the local queue after a restart.
"""

import asyncio
import json
import logging
from datetime import timedelta
from typing import Awaitable, Callable

from coordinator.app.lifecycle import now
from coordinator.app.settings import Settings

log = logging.getLogger(__name__)

Handler = Callable[[str], Awaitable[None]]
# Just over the coordinator's 600-second request timeout; it does not extend any planner step's own budget.
DISPATCH_DEADLINE = timedelta(seconds=605)


class LocalTaskQueue:
    MAX_ATTEMPTS = 5

    def __init__(self, handler: Handler):
        self.handler = handler
        self._running: set[asyncio.Task] = set()

    async def enqueue(self, op_id: str, delay: float):
        task = asyncio.create_task(self._run(op_id, delay))
        self._running.add(task)
        task.add_done_callback(self._running.discard)

    async def _run(self, op_id: str, delay: float):
        for attempt in range(self.MAX_ATTEMPTS):
            await asyncio.sleep(delay)
            try:
                await self.handler(op_id)
                return
            except Exception:
                log.exception("dispatch %s raised (attempt %d)", op_id, attempt + 1)
                delay = min(2.0 ** (attempt + 1), 60.0)

    async def close(self):
        for task in self._running:
            task.cancel()


class CloudTasksQueue:
    """Creates an HTTP task per step that POSTs {"op_id"} to /tasks/dispatch with an OIDC token."""

    def __init__(self, settings: Settings):
        from google.cloud import tasks_v2

        self.tasks_v2 = tasks_v2
        self.client = tasks_v2.CloudTasksAsyncClient()
        self.queue = self.client.queue_path(settings.project, settings.region, settings.tasks_queue_name)
        self.url = f"{settings.public_url}/tasks/dispatch"
        self.audience = settings.public_url
        self.service_account = settings.tasks_service_account

    async def enqueue(self, op_id: str, delay: float):
        task = self.tasks_v2.Task(
            http_request=self.tasks_v2.HttpRequest(
                http_method=self.tasks_v2.HttpMethod.POST, url=self.url,
                headers={"Content-Type": "application/json"}, body=json.dumps({"op_id": op_id}).encode(),
                oidc_token=self.tasks_v2.OidcToken(service_account_email=self.service_account, audience=self.audience)),
            schedule_time=now() + timedelta(seconds=delay), dispatch_deadline=DISPATCH_DEADLINE)
        await self.client.create_task(parent=self.queue, task=task)

    async def close(self):
        pass
