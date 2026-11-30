"""Example plug-in agent built with Google ADK that joins groups through the participant contract.

    python plugins/adk-agent/main.py --config plugins/adk-agent/config/dave.json

It is a separate program: it uses only the message formats in schemas/messages/, the A2A protocol
(a2a-sdk, JSON-RPC binding), and the coordinator's owner API, and imports nothing from coordinator/ or
representative/. It answers EvaluateProposal with an Evaluation data artifact and rejects RequestContext.
Every A2A request except the Agent Card needs the coordinator's bearer credential issued for this agent.
It also joins the groups its owner is invited to and serves the owner's approvals app (owner_app.py).
"""

import argparse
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
from a2a.server.routes import add_a2a_routes_to_fastapi, create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import (AgentCapabilities, AgentCard, AgentInterface, AgentSkill, HTTPAuthSecurityScheme,
                       SecurityRequirement, SecurityScheme, StringList)
from a2a.utils.constants import AGENT_CARD_WELL_KNOWN_PATH
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from evaluator import Evaluator, OwnerRecords
from owner_app import Coordinator, build_owner_app, join_invitations
from personal_context import Commitments, ParticipantLedger, PrivateEvidence
from schemas.proposals import proposal_errors

RPC_PATH = "/a2a/jsonrpc"
SYNC_SECONDS = 5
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
                    "proposals through the participant contract.",
        version="0.1.0",
        supported_interfaces=[AgentInterface(url=public_url.rstrip("/") + RPC_PATH, protocol_binding="JSONRPC",
                                             protocol_version="1.0")],
        capabilities=AgentCapabilities(streaming=False, push_notifications=False),
        default_input_modes=["application/json"],
        default_output_modes=["application/json"],
        skills=[AgentSkill(id="evaluate-proposal", name="Evaluate proposal",
                           description="Accepts one EvaluateProposal data part and returns an Evaluation data "
                                       "artifact. RequestContext is rejected.",
                           tags=["coordination"])],
        security_schemes={"coordinator": SecurityScheme(http_auth_security_scheme=HTTPAuthSecurityScheme(scheme="Bearer"))},
        security_requirements=[SecurityRequirement(schemes={"coordinator": StringList()})],
    )


def build_app(config: dict) -> FastAPI:
    data_dir = ROOT / config["data_dir"]
    credentials = json.loads((data_dir / "credentials.json").read_text(encoding="utf-8"))
    records = OwnerRecords(data_dir)
    card = agent_card(records.profile["name"], config["a2a"]["public_url"])
    handler = DefaultRequestHandler(
        agent_executor=ContractExecutor(Evaluator(records, config["model"]), data_dir / "grants.json"),
        task_store=InMemoryTaskStore(), agent_card=card)
    app = FastAPI(title=card.name)
    expected = f"Bearer {credentials['coordinator_token']}".encode()

    @app.middleware("http")
    async def require_coordinator(request: Request, call_next):
        if request.url.path != AGENT_CARD_WELL_KNOWN_PATH and not hmac.compare_digest(
                request.headers.get("authorization", "").encode(), expected):
            return JSONResponse({"error": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"})
        return await call_next(request)

    add_a2a_routes_to_fastapi(app, agent_card_routes=create_agent_card_routes(card),
                              jsonrpc_routes=create_jsonrpc_routes(handler, rpc_url=RPC_PATH))
    return app


async def serve(config: dict):
    data_dir = ROOT / config["data_dir"]
    credentials = json.loads((data_dir / "credentials.json").read_text(encoding="utf-8"))
    coordinator = Coordinator(config["coordinator_url"], credentials["owner_token"])
    profile = json.loads((data_dir / "profile.json").read_text(encoding="utf-8"))
    name = profile["name"]
    commitments = Commitments(data_dir)
    evidence = PrivateEvidence(data_dir)

    def private_evaluation(group_id, proposal_id=None):
        saved = evidence.get(group_id, proposal_id)
        if saved:
            saved["context_changed"] = saved.pop("context_revision") != OwnerRecords(data_dir).revision()
        return saved

    owner_app = build_owner_app(name, config["persona"], config["owner_page_url"], credentials, coordinator,
                                profile["timezone"], commitments=commitments, private_evaluation=private_evaluation,
                                grants_path=data_dir / "grants.json")
    join = join_invitations(coordinator, data_dir / "grants.json")

    async def keep_joining():
        while True:
            await asyncio.sleep(SYNC_SECONDS)
            try:
                await join()
                home = await coordinator.call("GET", "/api/owner/home")
                views = [await coordinator.call("GET", f"/api/groups/{g['id']}") for g in home["groups"] if not g.get("left")]
                await commitments.reconcile(views)
            except Exception:
                await commitments.reconcile([])
                log.exception("joining invitations failed; trying again")

    servers = [uvicorn.Server(uvicorn.Config(build_app(config), host=config["a2a"]["host"],
                                             port=config["a2a"]["port"], log_level="info")),
               uvicorn.Server(uvicorn.Config(owner_app, host="127.0.0.1",
                                             port=int(config["owner_page_url"].rsplit(":", 1)[1]), log_level="warning"))]
    await asyncio.gather(keep_joining(), *(s.serve() for s in servers))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, type=Path)
    config = json.loads(parser.parse_args().config.read_text(encoding="utf-8"))
    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    for noisy in ("httpx", "LiteLLM", "google_adk", "google_genai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    asyncio.run(serve(config))


if __name__ == "__main__":
    main()
