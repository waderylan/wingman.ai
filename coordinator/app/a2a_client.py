"""A2A client calls from the coordinator to a participant agent (a2a-sdk 1.x, JSON-RPC)."""

import httpx
from urllib.parse import urlsplit, unquote
from a2a.client import A2ACardResolver, A2AClientError, ClientConfig, create_client
from a2a.helpers import get_data_parts, new_data_part
from a2a.types import GetTaskRequest, Message, Role, SendMessageConfiguration, SendMessageRequest, Task
from a2a.utils.errors import A2AError, TaskNotFoundError

TIMEOUT = httpx.Timeout(20.0, connect=5.0)


class AgentUnavailable(Exception):
    pass


class TaskNotFound(AgentUnavailable):
    pass


def enrolled_endpoint(endpoint: str, enrolled: str) -> bool:
    try:
        target, base = urlsplit(endpoint), urlsplit(enrolled)
        def origin(url):
            return url.scheme.lower(), url.hostname, url.port or (443 if url.scheme.lower() == "https" else 80)
        if target.username or target.password or target.query or target.fragment or origin(target) != origin(base):
            return False
        path = unquote(target.path)
        if any(part in (".", "..") for part in path.split("/")) or "\\" in path:
            return False
        root = unquote(base.path).rstrip("/")
        return path == root or path.startswith(root + "/")
    except ValueError:
        return False


class A2AParticipantClient:
    async def _call(self, agent: dict, action):
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False,
                                     headers={"Authorization": f"Bearer {agent['coordinator_token']}"}) as http:
            try:
                card = await A2ACardResolver(http, agent["a2a_url"]).get_agent_card()
                if any(not enrolled_endpoint(i.url, agent["a2a_url"]) for i in card.supported_interfaces):
                    raise AgentUnavailable("agent card points outside the enrolled endpoint")
                async with await create_client(card, client_config=ClientConfig(streaming=False, httpx_client=http)) as client:
                    return await action(client)
            except TaskNotFoundError as exc:
                raise TaskNotFound(str(exc)[:300]) from exc
            except (A2AClientError, A2AError, httpx.HTTPError) as exc:
                raise AgentUnavailable(f"{type(exc).__name__}: {exc}"[:300]) from exc

    async def send(self, agent: dict, payload: dict, wait: bool = False) -> Task:
        """Sends one application message; with `wait`, returns the final task of a request the agent answers
        without waiting for a person (RequestContext)."""
        async def action(client):
            request = SendMessageRequest(
                message=Message(role=Role.ROLE_USER, message_id=payload["message_id"], parts=[new_data_part(payload)]),
                configuration=SendMessageConfiguration(return_immediately=not wait))
            async for event in client.send_message(request):
                if event.HasField("task"):
                    return event.task
            raise AgentUnavailable("agent answered without a task")
        return await self._call(agent, action)

    async def get_task(self, agent: dict, task_id: str) -> Task:
        return await self._call(agent, lambda client: client.get_task(GetTaskRequest(id=task_id)))


def answer_from(task: Task) -> dict | None:
    for artifact in task.artifacts:
        parts = get_data_parts(artifact.parts)
        if parts and isinstance(parts[0], dict):
            return parts[0]
    return None
