"""A2A server for one representative copy (a2a-sdk 1.x, JSON-RPC binding).

Exposes the Agent Card and the coordination adapter only (EvaluateProposal and RequestContext). Every request except the card
needs the coordinator's bearer credential issued for this copy.
"""

import asyncio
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
from representative.disclosure.gate import Refused, load_grants, release, release_context
from representative.disclosure.probing import RequestLedger
from representative.schemas import validation_errors
from schemas.proposals import proposal_errors

log = logging.getLogger(__name__)

RPC_PATH = "/a2a/jsonrpc"


SCHEMAS = {"EvaluateProposal": "evaluate-proposal.schema.json", "RequestContext": "request-context.schema.json"}


class CoordinationExecutor(AgentExecutor):
    """Answers EvaluateProposal with an Evaluation and RequestContext with a ContextAnswer.

    Every request is checked against the group grant and the probing limits before any personal
    record is read, and every request and its outcome is logged in the ledger.
    """

    def __init__(self, worker: CoordinationWorker, grants_path: Path, ledger: RequestLedger):
        self.worker = worker
        self.grants_path = grants_path
        self.ledger = ledger
        self._group_locks: dict[str, asyncio.Lock] = {}

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task or new_task_from_user_message(context.message)
        await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)
        requests = get_data_parts(context.message.parts)
        request = requests[0] if len(requests) == 1 and isinstance(requests[0], dict) else None
        schema_name = SCHEMAS.get(request.get("type")) if request else None
        errors = validation_errors(schema_name, request) if schema_name else [
            "expected one EvaluateProposal or RequestContext data part"]
        if errors:
            await updater.reject(new_text_message(f"invalid request: {errors[:3]}"))
            return
        lock = self._group_locks.setdefault(request["group_id"], asyncio.Lock())
        async with lock:
            await self._answer(request, updater)

    async def _answer(self, request: dict, updater: TaskUpdater):
        grant = load_grants(self.grants_path).get(request["group_id"])
        if grant and "pending_operations" in grant:
            await updater.failed(new_text_message("sharing update pending; retry later"))
            return
        refusal = self.ledger.refusal(request, grant)
        if refusal:
            await self._refuse(updater, request, refusal)
            return
        if request["type"] == "EvaluateProposal":
            if request["domain"] != grant.get("domain"):
                await self._refuse(updater, request, "group type does not match the owner's grant")
                return
            request = {**request, "domain": grant["domain"]}
            if proposal_errors(grant["domain"], request["fields"], request["terms"]):
                await self._refuse(updater, request, "proposal does not match the group's declared fields")
                return
        await updater.start_work()
        fingerprint = None
        try:
            if request["type"] == "RequestContext":
                answer = release_context(request, grant, self.worker.source)
            else:
                draft = await self.worker.evaluate(request)
                fingerprint = draft.get("_inputs_fingerprint") or self.worker.inputs_fingerprint(request)
                if fingerprint != self.worker.inputs_fingerprint(request):
                    self.worker.evaluation_finished(request, "stale")
                    await updater.failed(new_text_message("personal context changed during evaluation; retry later"))
                    return
                grant = load_grants(self.grants_path).get(request["group_id"])
                if grant and "pending_operations" in grant:
                    await updater.failed(new_text_message("sharing update pending; retry later"))
                    return
                if grant and request["domain"] != grant.get("domain"):
                    raise Refused("group type does not match the owner's grant")
                answer = release(request, draft, grant, self.worker.source.context_revision())
        except Refused as exc:
            await self._refuse(updater, request, str(exc))
            return
        except Exception:
            log.exception("%s failed for %s", request["type"], request["message_id"])
            await updater.failed(new_text_message("request failed; retry later"))
            return
        self.ledger.record(request, "released", fingerprint=fingerprint)
        if request["type"] == "EvaluateProposal":
            self.worker.evaluation_finished(request, "released")
        log.info("%s for group %s answered: %s", request["type"], request["group_id"],
                 {k: answer[k] for k in ("verdict", "reasons", "item", "field") if k in answer})
        await updater.add_artifact([new_data_part(answer)], name=answer["type"])
        await updater.complete()

    async def _refuse(self, updater: TaskUpdater, request: dict, reason: str):
        self.ledger.record(request, "refused", reason)
        log.warning("refused %s from group %s: %s", request["type"], request["group_id"], reason)
        await updater.reject(new_text_message(reason))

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
                           tags=["coordination"]),
                AgentSkill(id="request-context", name="Answer a context request",
                           description="Accepts one RequestContext data part and returns a ContextAnswer data "
                                       "artifact if the owner's grant permits the item; otherwise rejects the task.",
                           tags=["coordination"])],
        security_schemes={"coordinator": SecurityScheme(http_auth_security_scheme=HTTPAuthSecurityScheme(scheme="Bearer"))},
        security_requirements=[SecurityRequirement(schemes={"coordinator": StringList()})],
    )


def build_a2a_app(name: str, public_url: str, worker: CoordinationWorker, grants_path: Path, ledger: RequestLedger,
                  coordinator_token: str) -> FastAPI:
    card = agent_card(name, public_url)
    handler = DefaultRequestHandler(agent_executor=CoordinationExecutor(worker, grants_path, ledger),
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
