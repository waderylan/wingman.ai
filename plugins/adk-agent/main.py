"""Example plug-in agent built with Google ADK: a connected representative reached only over A2A.

    python plugins/adk-agent/main.py --config plugins/adk-agent/config/dave.json

It is a separate program: it uses only the message formats in schemas/messages/ and the A2A protocol
(a2a-sdk, JSON-RPC binding), and imports nothing from coordinator/ or representative/. It holds two bearer
keys in credentials.json and never the owner token. Requests with the groups key (coordinator_token) go to
the coordination handler, which answers EvaluateProposal with an Evaluation data artifact and rejects
RequestContext and text. Requests with the chat key (chat_token) go to a separate chat handler with its own
task store, which answers the owner's text and rejects data parts. Any other key is refused; only the Agent
Card is public.
"""

import asyncio
import hmac
import json
import logging
import sys
import uuid
from functools import cache
from pathlib import Path

import uvicorn
from a2a.helpers import get_data_parts, new_data_part, new_task_from_user_message, new_text_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import (AgentCapabilities, AgentCard, AgentInterface, AgentSkill, HTTPAuthSecurityScheme,
                       SecurityRequirement, SecurityScheme, StringList)
from a2a.utils.constants import AGENT_CARD_WELL_KNOWN_PATH
from dotenv import load_dotenv
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from starlette.applications import Starlette
from starlette.responses import JSONResponse

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from chat import ChatExecutor
from evaluator import Evaluator, OwnerRecords, build_model
from personal_context import ParticipantLedger
from schemas.proposals import proposal_errors

RPC_PATH = "/a2a/jsonrpc"
log = logging.getLogger("adk-agent")


@cache
def validator(name: str) -> Draft202012Validator:
    schemas = [json.loads(p.read_text(encoding="utf-8")) for p in (ROOT / "schemas").rglob("*.schema.json")]
    registry = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in schemas)
    return Draft202012Validator(next(s for s in schemas if s["$id"] == name), registry=registry)


def errors(name: str, document) -> list[str]:
    return [e.message for e in validator(name).iter_errors(document)]


class ContractExecutor(AgentExecutor):
    def __init__(self, evaluator: Evaluator, grants_path: Path):
        self.evaluator = evaluator
        self.grants_path = grants_path
        self.ledger = ParticipantLedger(grants_path.parent)
        self._evaluation_lock = asyncio.Lock()

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        async with self._evaluation_lock:
            await self._execute(context, event_queue)

    async def _execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task or new_task_from_user_message(context.message)
        await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)
        parts = get_data_parts(context.message.parts)
        if not parts:
            await updater.reject(new_text_message("this key answers coordination messages only, not chat"))
            return
        request = parts[0] if len(parts) == 1 and isinstance(parts[0], dict) else {}
        if request.get("type") == "RequestContext" and not errors("request-context.schema.json", request):
            await updater.reject(new_text_message("this agent does not answer context requests"))
            return
        invalid = errors("evaluate-proposal.schema.json", request)
        if invalid:
            await updater.reject(new_text_message(f"invalid request: {invalid[:3]}"))
            return
        grant = json.loads(self.grants_path.read_text(encoding="utf-8")).get(request["group_id"])
        if grant and "pending_operations" in grant:
            await updater.failed(new_text_message("sharing update pending; retry later"))
            return
        if not grant or grant.get("revoked") or "verdict" not in grant.get("operations", []):
            await updater.reject(new_text_message("no active grant for this group"))
            return
        if request["domain"] != grant.get("domain"):
            await updater.reject(new_text_message("group type does not match the owner's grant"))
            return
        request = {**request, "domain": grant["domain"]}
        if proposal_errors(grant["domain"], request["fields"], request["terms"]):
            await updater.reject(new_text_message("proposal does not match the group's declared fields"))
            return
        context_revision = self.evaluator.records.revision()
        original_grant = grant
        reserved = self.ledger.reserve(request, grant, context_revision)
        if reserved.get("refused"):
            await updater.reject(new_text_message(reserved["refused"]))
            return
        if reserved.get("pending"):
            await updater.failed(new_text_message(reserved["pending"]))
            return
        if reserved.get("answer"):
            await updater.add_artifact([new_data_part(reserved["answer"])], name="Evaluation")
            await updater.complete()
            return
        await updater.start_work()
        try:
            result = await self.evaluator.evaluate(request)
        except Exception:
            self.ledger.finish(request)
            log.exception("evaluation failed for %s", request["message_id"])
            await updater.failed(new_text_message("request failed; retry later"))
            return
        message_id = str(uuid.uuid4())
        grant = json.loads(self.grants_path.read_text(encoding="utf-8")).get(request["group_id"])
        if grant and "pending_operations" in grant:
            self.ledger.finish(request)
            await updater.failed(new_text_message("sharing update pending; retry later"))
            return
        if not grant or grant.get("revoked") or grant.get("domain") != request["domain"] \
                or "verdict" not in grant["operations"]:
            self.ledger.finish(request)
            await updater.reject(new_text_message("no active grant for this group"))
            return
        if grant != original_grant:
            self.ledger.finish(request)
            await updater.failed(new_text_message("sharing changed; retry current checks"))
            return
        if self.evaluator.records.revision() != context_revision:
            self.ledger.finish(request)
            await updater.failed(new_text_message("owner context changed; retry current checks"))
            return
        evaluation = {"schema_version": "1", "message_id": message_id, "group_id": request["group_id"],
                      "type": "Evaluation", "correlation_id": request["message_id"],
                      "proposal_id": request["proposal_id"], "proposal_version": request["proposal_version"],
                      "verdict": result["verdict"],
                      "reasons": result["reasons"] if "reason_categories" in grant["operations"] else [],
                      "grant_revision": grant["revision"], "context_revision": self.evaluator.records.revision()}
        if errors("evaluation.schema.json", evaluation):
            self.ledger.finish(request)
            log.error("built an invalid Evaluation: %s", errors("evaluation.schema.json", evaluation))
            await updater.failed(new_text_message("request failed; retry later"))
            return
        log.info("version %d of %s: %s (model said %s; %d model calls, %s tokens)", request["proposal_version"],
                 request["group_id"], {k: evaluation[k] for k in ("verdict", "reasons")}, result["model_verdict"],
                 result["model_calls"], result["tokens"])
        self.ledger.finish(request, evaluation)
        await updater.add_artifact([new_data_part(evaluation)], name="Evaluation")
        await updater.complete()

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        await TaskUpdater(event_queue, context.task_id, context.context_id).cancel()


def agent_card(name: str, public_url: str) -> AgentCard:
    return AgentCard(
        name=f"{name}'s representative (Google ADK)",
        description=f"Personal agent of {name} (simulated persona), built with Google ADK. Evaluates group "
                    "proposals through the participant contract and answers its owner's text chat.",
        version="0.2.0",
        supported_interfaces=[AgentInterface(url=public_url.rstrip("/") + RPC_PATH, protocol_binding="JSONRPC",
                                             protocol_version="1.0")],
        capabilities=AgentCapabilities(streaming=False, push_notifications=False),
        default_input_modes=["text/plain", "application/json"],
        default_output_modes=["text/plain", "application/json"],
        skills=[AgentSkill(id="evaluate-proposal", name="Evaluate proposal",
                           description="Groups key. Accepts one EvaluateProposal data part and returns an "
                                       "Evaluation data artifact. RequestContext is rejected.",
                           tags=["coordination"], input_modes=["application/json"], output_modes=["application/json"]),
                AgentSkill(id="chat", name="Chat",
                           description="Chat key. Answers the owner's text messages about their calendar and "
                                       "preferences in one text artifact. Cannot change anything.",
                           tags=["chat"], input_modes=["text/plain"], output_modes=["text/plain"])],
        security_schemes={key: SecurityScheme(http_auth_security_scheme=HTTPAuthSecurityScheme(scheme="Bearer"))
                          for key in ("groups_key", "chat_key")},
        security_requirements=[SecurityRequirement(schemes={key: StringList()}) for key in ("groups_key", "chat_key")],
    )


class KeyRouter:
    """Sends each request to the app for its bearer key: the card is public, any other key is refused."""

    def __init__(self, card_app, groups_app, chat_app, groups_key: str, chat_key: str):
        self.card_app = card_app
        self.keyed = [(f"Bearer {groups_key}".encode(), groups_app), (f"Bearer {chat_key}".encode(), chat_app)]

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while (await receive())["type"] != "lifespan.shutdown":
                await send({"type": "lifespan.startup.complete"})
            await send({"type": "lifespan.shutdown.complete"})
            return
        if scope["path"] == AGENT_CARD_WELL_KNOWN_PATH:
            return await self.card_app(scope, receive, send)
        presented = dict(scope["headers"]).get(b"authorization", b"")
        matches = [app for expected, app in self.keyed if hmac.compare_digest(presented, expected)]
        if matches:
            return await matches[0](scope, receive, send)
        await JSONResponse({"error": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"})(
            scope, receive, send)


def build_app(config: dict) -> KeyRouter:
    data_dir = ROOT / config["data_dir"]
    credentials = json.loads((data_dir / "credentials.json").read_text(encoding="utf-8"))
    records = OwnerRecords(data_dir)
    card = agent_card(records.profile["name"], config["a2a"]["public_url"])
    groups = DefaultRequestHandler(
        agent_executor=ContractExecutor(Evaluator(records, config["model"]), data_dir / "grants.json"),
        task_store=InMemoryTaskStore(), agent_card=card)
    chat = DefaultRequestHandler(agent_executor=ChatExecutor(records, build_model(config["model"])),
                                 task_store=InMemoryTaskStore(), agent_card=card)
    return KeyRouter(Starlette(routes=create_agent_card_routes(card)),
                     Starlette(routes=create_jsonrpc_routes(groups, rpc_url=RPC_PATH)),
                     Starlette(routes=create_jsonrpc_routes(chat, rpc_url=RPC_PATH)),
                     credentials["coordinator_token"], credentials["chat_token"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, type=Path)
    config = json.loads(parser.parse_args().config.read_text(encoding="utf-8"))
    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    for noisy in ("httpx", "LiteLLM", "google_adk", "google_genai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    uvicorn.run(build_app(config), host=config["a2a"]["host"], port=config["a2a"]["port"], log_level="info")


if __name__ == "__main__":
    main()
