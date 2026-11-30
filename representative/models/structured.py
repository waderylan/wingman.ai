"""Pydantic AI structured output over the configured model transport."""

import json
import os

from pydantic_ai import Agent, ModelRetry, RunContext, StructuredDict, ToolOutput
from pydantic_ai.messages import (ModelRequest, ModelResponse, RetryPromptPart, SystemPromptPart,
                                  TextPart, ToolCallPart, ToolReturnPart, UserPromptPart)
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.usage import UsageLimits

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")


async def structured_result(client, messages, *, name, description, schema, validate, observe=None):
    system = messages[0]["content"]

    async def complete(history, info):
        request = [{"role": "system", "content": system}]
        for message in history:
            if isinstance(message, ModelResponse):
                item = {"role": "assistant", "content": "".join(p.content for p in message.parts if isinstance(p, TextPart))}
                calls = [{"id": p.tool_call_id, "type": "function", "function": {
                    "name": p.tool_name, "arguments": p.args_as_json_str()}}
                    for p in message.parts if isinstance(p, ToolCallPart)]
                if calls:
                    item["tool_calls"] = calls
                request.append(item)
            else:
                for part in message.parts:
                    if isinstance(part, (UserPromptPart, SystemPromptPart)):
                        request.append({"role": "system" if isinstance(part, SystemPromptPart) else "user",
                                        "content": part.content})
                    elif isinstance(part, (RetryPromptPart, ToolReturnPart)):
                        content = part.model_response() if isinstance(part, RetryPromptPart) else part.model_response_str()
                        if part.tool_name:
                            request.append({"role": "tool", "tool_call_id": part.tool_call_id,
                                            "content": content if isinstance(content, str) else json.dumps(content)})
                        else:
                            request.append({"role": "user", "content": content})
        specs = [{"type": "function", "function": {"name": tool.name, "description": tool.description,
                  "parameters": tool.parameters_json_schema}} for tool in info.output_tools]
        result = await client.complete(request, specs)
        parts = [TextPart(result.content)] if result.content else []
        for call in result.tool_calls:
            if observe:
                observe(call.arguments, call.parse_error)
            parts.append(ToolCallPart(call.name, call.arguments, call.id))
        return ModelResponse(parts=parts, model_name=result.model, provider_name=result.provider,
                             metadata={"malformed_tool_calls": sum(bool(call.parse_error) for call in result.tool_calls)})

    def validate_unambiguous(ctx: RunContext, output):
        response = next(message for message in reversed(ctx.messages) if isinstance(message, ModelResponse))
        calls = [part for part in response.parts if isinstance(part, ToolCallPart)]
        try:
            arguments = [call.args_as_dict(raise_if_invalid=True) for call in calls]
        except ValueError:
            arguments = []
        if (not arguments or (response.metadata or {}).get("malformed_tool_calls")
                or any(call.tool_name != name for call in calls)
                or any(value != arguments[0] for value in arguments[1:])):
            raise ModelRetry(f"Call {name} exactly once with one corrected result. Conflicting or malformed outputs were not accepted.")
        return validate(output)

    output = StructuredDict(schema, name="StructuredOutput", validate=True)
    agent = Agent(FunctionModel(complete), output_type=ToolOutput(output, name=name, description=description), retries=2)
    agent.output_validator(validate_unambiguous)
    history = [ModelRequest(parts=[UserPromptPart(m["content"])]) if m["role"] == "user"
               else ModelResponse(parts=[TextPart(m["content"])]) for m in messages[1:-1]]
    result = await agent.run(messages[-1]["content"], message_history=history, usage_limits=UsageLimits(request_limit=3))
    return result.output
