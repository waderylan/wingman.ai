"""The configured ADK model admits every underlying SDK retry before it sends."""

import asyncio
import sys
from pathlib import Path

import httpx
from google.adk.models.llm_request import LlmRequest
from google.genai import types

PLUGIN = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PLUGIN), str(PLUGIN.parents[1])]

import evaluator
from shared.models.quota import QuotaTransport


def test_adk_sdk_retry_requests_its_own_shared_capacity(monkeypatch):
    monkeypatch.setenv("NVIDIA_BASE_URL", "https://nvidia.invalid/v1")
    monkeypatch.setenv("NVIDIA_API_KEY", "simulated-key")

    class Quota:
        calls = 0

        async def allow(self, provider, *, credential=None):
            assert provider == "nvidia"
            assert credential == "simulated-key"
            self.calls += 1
            return True

    quota = Quota()
    sends = []

    def respond(request):
        sends.append(request)
        assert quota.calls == len(sends)
        if len(sends) == 1:
            return httpx.Response(503, headers={"Retry-After": "0"}, json={"error": {"message": "busy"}})
        return httpx.Response(200, json={"id": "simulated-reply", "object": "chat.completion", "created": 1,
            "model": "nvidia/nemotron-3.5-lightning-30b-a3b", "choices": [{"index": 0, "finish_reason": "stop",
            "message": {"role": "assistant", "content": "Ready."}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}})

    monkeypatch.setattr(evaluator, "RemoteQuota", lambda: quota)
    monkeypatch.setattr(evaluator, "QuotaTransport", lambda provider, admission:
        QuotaTransport(provider, admission, httpx.MockTransport(respond)))

    async def scenario():
        model = evaluator.build_model({"name": "openai/nvidia/nemotron-3.5-lightning-30b-a3b",
                                       "base_url_env": "NVIDIA_BASE_URL", "key_env": "NVIDIA_API_KEY"})
        try:
            request = LlmRequest(model=model.model, contents=[types.Content(role="user", parts=[types.Part(text="Hello")])])
            replies = [reply async for reply in model.generate_content_async(request)]
            assert replies[-1].content.parts[0].text == "Ready."
        finally:
            await model.close()
        assert model._provider_client.is_closed()
    asyncio.run(scenario())
    assert quota.calls == len(sends) == 2


def test_alias_credential_on_nvidia_endpoint_cannot_skip_denied_quota(monkeypatch):
    import pytest
    from shared.models.quota import quota_identity
    monkeypatch.setenv("ALT_NVIDIA_BASE", "https://integrate.api.nvidia.com/v1")
    monkeypatch.setenv("ALT_NVIDIA_KEY", "same-provider-credential")
    monkeypatch.setenv("NVIDIA_API_KEY", "different-canonical-credential")
    identities, sends = [], []

    class Denied:
        async def allow(self, provider, *, credential=None):
            identities.append((provider, quota_identity(provider, credential)))
            return False

    def provider(request):
        sends.append(request)
        raise AssertionError("The denied request must not reach the provider")

    monkeypatch.setattr(evaluator, "RemoteQuota", Denied)
    monkeypatch.setattr(evaluator, "QuotaTransport", lambda name, admission:
        QuotaTransport(name, admission, httpx.MockTransport(provider)))

    async def scenario():
        model = evaluator.build_model({"name": "openai/nvidia/nemotron-3.5-lightning-30b-a3b",
                                       "base_url_env": "ALT_NVIDIA_BASE", "key_env": "ALT_NVIDIA_KEY"})
        try:
            request = LlmRequest(model=model.model, contents=[types.Content(role="user", parts=[types.Part(text="Hello")])])
            with pytest.raises(Exception):
                [reply async for reply in model.generate_content_async(request)]
        finally:
            await model.close()
    asyncio.run(scenario())
    assert identities and all(identity == ("nvidia", quota_identity("nvidia", "same-provider-credential"))
                              for identity in identities)
    assert sends == []
