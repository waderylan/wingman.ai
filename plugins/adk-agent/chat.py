"""Owner chat: answers the owner's text messages with a Google ADK agent that can only read local records.

One ADK session per A2A context id, kept in memory. The agent has no write tools; it reads the owner's
preferences and calendar the same way the evaluator does.
"""

import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from a2a.helpers import get_data_parts, get_text_parts, new_task_from_user_message, new_text_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.tasks import TaskUpdater
from google.adk.agents import LlmAgent, RunConfig
from google.adk.runners import InMemoryRunner
from google.genai import types

from evaluator import MAX_CALENDAR_WINDOW, OwnerRecords

APP_NAME = "adk-chat"
MAX_MODEL_CALLS = 6
log = logging.getLogger("adk-agent")

INSTRUCTION = """You are the personal agent of {name}, a simulated user, and you are chatting with {name} directly. It is now {now}.
Answer from {name}'s stored preferences below and, for anything about dates or times, from get_calendar. You can only read; you cannot change anything, so say so if asked to.
Reply in one or two plain sentences. These preferences and the calendar are everything you know about {name}: never add hobbies, events or preferences they do not contain. If they do not answer a question, say so.
Stored preferences: {preferences}"""


class ChatExecutor(AgentExecutor):
    def __init__(self, records: OwnerRecords, model):
        def instruction(_context) -> str:
            """Rebuilt every turn, so the reply is grounded in the current records even when no tool is called."""
            now = datetime.now(ZoneInfo(records.profile["timezone"])).strftime("%A %Y-%m-%d %H:%M %Z")
            return INSTRUCTION.format(name=records.profile["name"], now=now, preferences=json.dumps(records.preferences()))

        self.agent = LlmAgent(name="chat_agent", model=model, tools=self._tools(records), instruction=instruction)
        self.runner = InMemoryRunner(agent=self.agent, app_name=APP_NAME)

    @staticmethod
    def _tools(records: OwnerRecords) -> list:
        def get_current_time() -> dict:
            """The current date and time in the owner's time zone."""
            return {"now": datetime.now(ZoneInfo(records.profile["timezone"])).isoformat()}

        def get_preferences() -> dict:
            """List the owner's stored preferences (hard or soft, explicit or inferred)."""
            return {"preferences": records.preferences()}

        def get_calendar(start: str, end: str) -> dict:
            """List the owner's calendar events overlapping a time range of at most 14 days.

            Args:
                start: ISO 8601 date-time with offset.
                end: ISO 8601 date-time with offset.
            """
            try:
                window = datetime.fromisoformat(start), datetime.fromisoformat(end)
            except ValueError:
                return {"error": "start and end must be ISO 8601 date-times with an offset"}
            if not (window[0].tzinfo and window[1].tzinfo and window[0] < window[1] <= window[0] + MAX_CALENDAR_WINDOW):
                return {"error": "start and end need offsets, start < end, and at most 14 days apart"}
            return {"events": [{k: e[k] for k in ("start", "end", "tentative")} | {"title": e["summary"]}
                               for e in records.events_between(*window)]}

        return [get_current_time, get_preferences, get_calendar]

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task or new_task_from_user_message(context.message)
        await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)
        text = "\n".join(get_text_parts(context.message.parts)).strip()
        if get_data_parts(context.message.parts) or not text:
            await updater.reject(new_text_message("this key answers text chat only"))
            return
        await updater.start_work()
        try:
            reply = await self._reply(task.context_id, text)
        except Exception:
            log.exception("chat reply failed")
            await updater.failed(new_text_message("request failed; retry later"))
            return
        if not reply:
            await updater.failed(new_text_message("no reply; retry later"))
            return
        await updater.add_artifact([new_text_part(reply)], name="Reply")
        await updater.complete()

    async def _reply(self, context_id: str, text: str) -> str:
        sessions = self.runner.session_service
        if not await sessions.get_session(app_name=APP_NAME, user_id="owner", session_id=context_id):
            await sessions.create_session(app_name=APP_NAME, user_id="owner", session_id=context_id)
        reply = ""
        async for event in self.runner.run_async(
                user_id="owner", session_id=context_id, new_message=types.Content(role="user", parts=[types.Part(text=text)]),
                run_config=RunConfig(max_llm_calls=MAX_MODEL_CALLS)):
            if event.is_final_response() and event.content and event.content.parts:
                reply = "".join(part.text or "" for part in event.content.parts if not part.thought).strip()
        return reply

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        await TaskUpdater(event_queue, context.task_id, context.context_id).cancel()
