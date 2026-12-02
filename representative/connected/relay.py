"""The chat relay of a connected account (spec section 10): the owner's Chat messages go to the owner's own agent as
A2A text messages with the chat key, never the owner token or the groups key.

The browser's operation id is the message id and one context id per owner is kept in the state directory. A
message is sent with returnImmediately and its task is polled with GetTask. The task id is kept per operation
id, so a retry polls the same task instead of sending again; if the agent no longer knows the task, the same
message id is sent again. Calls go only to the JSON-RPC address under the connected URL, without redirects. The
transcript (`relay_transcript.jsonl`) uses the hosted chat's entry format and never reaches the coordinator; each
finished turn also writes one row to `relay_ledger.jsonl` for the under-the-hood inspector.
"""

import asyncio
import json
import time
import uuid
from pathlib import Path

import httpx

from representative.agent.progress import Progress
from representative.connected.connect import A2A_HEADERS, TIMEOUT, get_task, task_not_found
from representative.json_files import write_json
from schemas.agent_urls import enrolled_endpoint

REPLY_SECONDS = 120
POLL_SECONDS = 1.0
LEDGER_TEXT_LIMIT = 4000
TERMINAL = ("TASK_STATE_COMPLETED", "TASK_STATE_FAILED", "TASK_STATE_CANCELED", "TASK_STATE_REJECTED",
            "TASK_STATE_INPUT_REQUIRED", "TASK_STATE_AUTH_REQUIRED")
NO_TEXT = {"TASK_STATE_FAILED": "It couldn't answer that. Try again.",
           "TASK_STATE_REJECTED": "It didn't accept that message.",
           "TASK_STATE_CANCELED": "It stopped before answering."}


class NoReply(Exception):
    """The agent has not finished the task in time; a retry with the same operation id continues it."""


class Unreachable(Exception):
    """The agent did not answer the call."""


def reply_text(task: dict) -> str:
    """The text of the task's last artifact that has any, or else of its status message."""
    for artifact in reversed(task.get("artifacts", [])):
        text = "\n".join(p["text"] for p in artifact.get("parts", []) if p.get("text"))
        if text.strip():
            return text.strip()
    message = task.get("status", {}).get("message", {})
    return "\n".join(p["text"] for p in message.get("parts", []) if p.get("text")).strip()


def clipped(value) -> str:
    text = json.dumps(value)
    return text if len(text) <= LEDGER_TEXT_LIMIT else text[:LEDGER_TEXT_LIMIT] + "…"


class ChatRelay:
    def __init__(self, data_dir: Path, agent: dict, chat_key: str, transport: httpx.AsyncBaseTransport | None = None):
        """`agent` is the connected agent's `{url, rpc_url, name, chat}`; `transport` is for tests."""
        if not enrolled_endpoint(agent["rpc_url"], agent["url"]):
            raise ValueError("the agent's JSON-RPC address is outside its connected URL")
        self.agent = agent
        self.chat_key = chat_key
        self.transport = transport
        self.transcript_path = data_dir / "relay_transcript.jsonl"
        self.ledger_path = data_dir / "relay_ledger.jsonl"
        self.tasks_path = data_dir / "relay_tasks.json"
        self.context_path = data_dir / "relay_context"
        self.progress = Progress()
        self._lock = asyncio.Lock()
        self._operations: dict[str, asyncio.Task] = {}
        self._closed = False

    @staticmethod
    def _lines(path: Path) -> list[dict]:
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def transcript(self) -> list[dict]:
        return self._lines(self.transcript_path)

    @staticmethod
    def _append(path: Path, entry: dict):
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    def _context_id(self) -> str:
        if not self.context_path.exists():
            self.context_path.write_text(str(uuid.uuid4()), encoding="utf-8")
        return self.context_path.read_text(encoding="utf-8").strip()

    def _tasks(self) -> dict:
        return json.loads(self.tasks_path.read_text(encoding="utf-8")) if self.tasks_path.exists() else {}

    def _save_task(self, operation_id: str, task_id: str, request: dict):
        """The task the agent made for this operation and the SendMessage that made it."""
        tasks = self._tasks()
        tasks[operation_id] = {"task_id": task_id, "request": request}
        write_json(self.tasks_path, tasks)

    async def reply(self, text: str, operation_id: str) -> dict:
        """Coalesce overlapping local requests through task receipt and reply persistence."""
        if self._closed:
            raise Unreachable("The Chat runtime closed")
        task = self._operations.get(operation_id)
        if task is None:
            task = asyncio.create_task(self._reply(text, operation_id))
            self._operations[operation_id] = task
            def finished(done):
                self._operations.pop(operation_id, None)
                if not done.cancelled():
                    done.exception()
            task.add_done_callback(finished)
        return await asyncio.shield(task)

    async def close(self):
        self._closed = True
        tasks = list(self._operations.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _reply(self, text: str, operation_id: str) -> dict:
        async with self._lock:
            earlier = self.transcript()
            recorded = next((e for e in earlier if e.get("operation_id") == operation_id
                             and e["role"] == "representative"), None)
            if recorded:
                return recorded
            if not any(e.get("operation_id") == operation_id and e["role"] == "owner" for e in earlier):
                self._append(self.transcript_path, {"role": "owner", "text": text, "at": time.time(),
                                                    "operation_id": operation_id})
                owner_text = text
            else:
                owner_text = next(e["text"] for e in earlier if e.get("operation_id") == operation_id)
        try:
            return await self._relay(owner_text, operation_id)
        finally:
            self.progress.done(operation_id)

    async def _call(self, http: httpx.AsyncClient, method: str, params: dict) -> tuple[dict, dict, dict]:
        """The call's result ({} when the agent does not know the task), the request sent and the reply."""
        try:
            if method == "GetTask":
                response = await get_task(http, self.agent["rpc_url"], self.chat_key, params["id"])
            else:
                response = await http.post(self.agent["rpc_url"], headers={
                    "Authorization": f"Bearer {self.chat_key}", **A2A_HEADERS}, json={
                    "jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": method, "params": params})
        except httpx.HTTPError as exc:
            raise Unreachable(str(exc)) from exc
        body = json.loads(response.request.content)
        try:
            reply = response.json()
        except ValueError:
            reply = {"status": response.status_code}
        if task_not_found(response):
            return {}, body, reply
        if response.status_code != 200 or not isinstance(reply.get("result"), dict):
            raise Unreachable(f"{method} answered {response.status_code}")
        return reply["result"], body, reply

    async def _relay(self, text: str, operation_id: str) -> dict:
        started = time.time()
        name = self.agent["name"]
        task = {}
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, transport=self.transport) as http:
            sent = self._tasks().get(operation_id)
            if sent:
                task, _, reply = await self._call(http, "GetTask", {"id": sent["task_id"]})
                request = sent["request"]
            if not task:
                self.progress.step(operation_id, "Sending")
                message = {"messageId": operation_id, "contextId": self._context_id(), "role": "ROLE_USER",
                           "parts": [{"text": text}]}
                result, request, reply = await self._call(http, "SendMessage", {
                    "message": message, "configuration": {"returnImmediately": True}})
                if "message" in result:  # the agent answered at once, without a task
                    task = {"status": {"state": "TASK_STATE_COMPLETED", "message": result["message"]}}
                elif result.get("task", {}).get("id"):
                    task = result["task"]
                    self._save_task(operation_id, task["id"], request)
                else:
                    raise Unreachable("SendMessage returned no task")
            self.progress.step(operation_id, f"Waiting for {name}")
            while task.get("status", {}).get("state") not in TERMINAL:
                if time.time() - started > REPLY_SECONDS:
                    raise NoReply(operation_id)
                await asyncio.sleep(POLL_SECONDS)
                polled, _, reply = await self._call(http, "GetTask", {"id": task["id"]})
                task = polled or task
        state = task["status"]["state"]
        entry = {"role": "representative", "text": reply_text(task) or NO_TEXT.get(state, ""),
                 "operation_id": operation_id, "at": time.time()}
        async with self._lock:
            if not any(e.get("operation_id") == operation_id and e["role"] == "representative" for e in self.transcript()):
                self._append(self.transcript_path, entry)
                self._append(self.ledger_path, {
                    "operation_id": operation_id, "at": entry["at"], "seconds": round(entry["at"] - started, 3),
                    "status": state, "agent": name, "request": clipped(request), "reply": clipped(reply)})
        return entry
