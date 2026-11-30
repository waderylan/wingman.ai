import asyncio
import sys
from pathlib import Path

import pytest
from google.adk.agents import LlmAgent
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import InMemoryRunner
from google.genai import types

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evaluator import single_terminal_result


@pytest.mark.parametrize("second", ["objection", "acceptable"])
def test_real_adk_preflights_terminal_calls_before_executing_tools(second):
    writes = []
    class Model(BaseLlm):
        model: str = "controlled-simulated-model"
        async def generate_content_async(self, llm_request, stream=False):
            yield LlmResponse(content=types.Content(role="model", parts=[
                types.Part.from_function_call(name="submit_evaluation", args={"verdict": value})
                for value in ("acceptable", second)]))
    def submit_evaluation(verdict: str, tool_context) -> dict:
        writes.append(verdict)
        tool_context.actions.skip_summarization = True
        return {"status": "submitted"}
    from google.adk.tools import ToolContext
    submit_evaluation.__annotations__["tool_context"] = ToolContext
    async def exercise():
        agent = LlmAgent(name="controlled", model=Model(), tools=[submit_evaluation],
                         after_model_callback=single_terminal_result)
        runner = InMemoryRunner(agent=agent, app_name="controlled")
        session = await runner.session_service.create_session(app_name="controlled", user_id="owner")
        try:
            async for _ in runner.run_async(user_id="owner", session_id=session.id,
                    new_message=types.Content(role="user", parts=[types.Part(text="Evaluate these exact terms")])):
                pass
        finally:
            await runner.close()
    if second == "objection":
        with pytest.raises(RuntimeError, match="Conflicting terminal"):
            asyncio.run(exercise())
        assert writes == []
    else:
        asyncio.run(exercise())
        assert writes == ["acceptable"]
