"""A2A server for one representative copy (a2a-sdk 1.x, JSON-RPC binding).

Exposes the Agent Card and the coordination adapter only. Every request except the card
needs the coordinator's bearer credential issued for this copy.
"""

import hmac
import logging
from pathlib import Path

from a2a.helpers import get_data_parts, new_data_part, new_task_from_user_message, new_text_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import add_a2a_routes_to_fastapi, create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import (AgentCapabilities, AgentCard, AgentInterface, AgentSkill, HTTPAuthSecurityScheme,
                       SecurityRequirement, SecurityScheme, StringList)
from a2a.utils.constants import AGENT_CARD_WELL_KNOWN_PATH
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from representative.a2a_adapter.worker import CoordinationWorker
from representative.disclosure.gate import Refused, load_grants, release
from representative.schemas import validation_errors

log = logging.getLogger(__name__)

RPC_PATH = "/a2a/jsonrpc"


class EvaluationExecutor(AgentExecutor):
    def __init__(self, worker: CoordinationWorker, grants_path: Path):
        self.worker = worker
        self.grants_path = grants_path

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task or new_task_from_user_message(context.message)
        await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)
        requests = get_data_parts(context.message.parts)
        request = requests[0] if len(requests) == 1 else None
        errors = validation_errors("evaluate-proposal.schema.json", request) if request is not None else ["expected one data part"]
        if errors:
            await updater.reject(new_text_message(f"invalid EvaluateProposal: {errors[:3]}"))
            return
        grant = load_grants(self.grants_path).get(request["group_id"])
        if not grant or grant.get("revoked"):
            await updater.reject(new_text_message("no active grant for this group"))
            return
        await updater.start_work()
        try:
            draft = await self.worker.evaluate(request)
            answer = release(request, draft, grant, self.worker.source.context_revision())
        except Refused as exc:
            await updater.reject(new_text_message(str(exc)))
            return
        except Exception:
            log.exception("evaluation failed for %s", request["message_id"])
            await updater.failed(new_text_message("evaluation failed; retry later"))
            return
        log.info("evaluation %s v%s -> %s %s", request["proposal_id"], request["proposal_version"],
                 answer["verdict"], answer["reasons"])
        await updater.add_artifact([new_data_part(answer)], name="evaluation")
        await updater.complete()

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        await TaskUpdater(event_queue, context.task_id, context.context_id).cancel()


def agent_card(name: str, public_url: str) -> AgentCard:
    return AgentCard(
        name=f"{name} representative",
        description=f"Personal representative of {name} (simulated persona). Evaluates group proposals "
                    "and answers only within the owner's group grant.",
        version="0.1.0",
        supported_interfaces=[AgentInterface(url=public_url.rstrip("/") + RPC_PATH, protocol_binding="JSONRPC",
                                             protocol_version="1.0")],
        capabilities=AgentCapabilities(streaming=False, push_notifications=False),
        default_input_modes=["application/json"],
        default_output_modes=["application/json"],
        skills=[AgentSkill(id="evaluate-proposal", name="Evaluate proposal",
                           description="Accepts one EvaluateProposal data part (schemas/messages) and returns an "
                                       "Evaluation data artifact.",
                           tags=["coordination"])],
        security_schemes={"coordinator": SecurityScheme(http_auth_security_scheme=HTTPAuthSecurityScheme(scheme="Bearer"))},
        security_requirements=[SecurityRequirement(schemes={"coordinator": StringList()})],
    )


def build_a2a_app(name: str, public_url: str, worker: CoordinationWorker, grants_path: Path,
                  coordinator_token: str) -> FastAPI:
    card = agent_card(name, public_url)
    handler = DefaultRequestHandler(agent_executor=EvaluationExecutor(worker, grants_path),
                                    task_store=InMemoryTaskStore(), agent_card=card)
    app = FastAPI(title=card.name)

    @app.middleware("http")
    async def require_coordinator(request: Request, call_next):
        if request.url.path != AGENT_CARD_WELL_KNOWN_PATH:
            supplied = request.headers.get("authorization", "")
            if not hmac.compare_digest(supplied.encode(), f"Bearer {coordinator_token}".encode()):
                return JSONResponse({"error": "unauthorized"}, status_code=401,
                                    headers={"WWW-Authenticate": "Bearer"})
        return await call_next(request)

    add_a2a_routes_to_fastapi(app, agent_card_routes=create_agent_card_routes(card),
                              jsonrpc_routes=create_jsonrpc_routes(handler, rpc_url=RPC_PATH))
    return app
