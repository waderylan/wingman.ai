"""A2A client calls from the coordinator to a participant agent (a2a-sdk 1.x, JSON-RPC)."""

import httpx
from a2a.client import A2ACardResolver, A2AClientError, ClientConfig, create_client
from a2a.helpers import get_data_parts, get_text_parts, new_data_part, new_text_part
from a2a.types import GetTaskRequest, Message, Role, SendMessageConfiguration, SendMessageRequest, Task
from a2a.utils.errors import A2AError, TaskNotFoundError

from coordinator.app.schemas import schema
from schemas.agent_urls import enrolled_endpoint

TIMEOUT = httpx.Timeout(20.0, connect=5.0)
REPLY_TEXT_LIMIT = 16 * 1024


def reply_format() -> str:
    """The one line, sent with EvaluateProposal, that tells an agent answering in text what to reply."""
    properties = schema("evaluation.schema.json")["properties"]
    options = lambda values: " | ".join(f'"{v}"' for v in values)
    categories = properties["reasons"]["items"]["properties"]["category"]["enum"]
    return ('Reply with one JSON object: {"verdict": ' + options(properties["verdict"]["enum"]) +
            ', "reasons": [{"category": ' + options(categories) +
            ', "field": "<one of the proposal\'s fields>"}]}')


class AgentUnavailable(Exception):
    pass


class TaskNotFound(AgentUnavailable):
    pass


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
            parts = [new_data_part(payload)]
            if payload["type"] == "EvaluateProposal":
                parts.append(new_text_part(reply_format()))
            request = SendMessageRequest(
                message=Message(role=Role.ROLE_USER, message_id=payload["message_id"], parts=parts),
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


def reply_text(task: Task) -> str | None:
    """The text of the last artifact that has any, cut to the size limit."""
    for artifact in reversed(task.artifacts):
        text = "\n".join(get_text_parts(artifact.parts))
        if text.strip():
            return text[:REPLY_TEXT_LIMIT]
    return None
