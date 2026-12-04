"""Provider admission for trusted stack clients; request contents stay with their caller."""

import hashlib
import json
import os
from urllib.parse import urlsplit

import httpx

from shared.models.catalog import MODELS, PROVIDERS


class QuotaUnavailable(Exception):
    """No limited-provider request may be dispatched without authoritative admission."""


def model_provider(config: dict) -> str:
    """Resolve provider metadata without depending on a credential environment-variable name.

    Explicit provider, endpoint, registered model and canonical variable names must agree.
    Unknown and contradictory configurations cannot silently disable shared admission.
    """
    endpoint = os.environ.get(config["base_url_env"], "").rstrip("/")
    host = urlsplit(endpoint).hostname
    signals = set()
    explicit = config.get("provider")
    if explicit:
        if explicit not in PROVIDERS:
            raise QuotaUnavailable("The configured model provider is unknown")
        signals.add(explicit)
    registered = MODELS.get(config["name"].removeprefix("openai/"))
    if registered:
        signals.add(registered["provider"])
    for provider, metadata in PROVIDERS.items():
        configured_endpoint = os.environ.get(metadata["base_url_env"], "").rstrip("/")
        if ((host and host in metadata.get("hosts", [])) or
                (endpoint and endpoint == configured_endpoint) or config["key_env"] == metadata["key_env"]):
            signals.add(provider)
    if len(signals) != 1:
        raise QuotaUnavailable("Configure one consistent model provider before making model calls")
    return signals.pop()


def quota_identity(provider: str, credential: str | None = None) -> str:
    config = PROVIDERS[provider]
    credential = credential if credential is not None else os.environ.get(config["key_env"], "")
    if not credential:
        raise QuotaUnavailable("Provider credentials are not configured")
    return hashlib.sha256(json.dumps([provider, credential]).encode()).hexdigest()


class RemoteQuota:
    """Reserve capacity through the coordinator's enrollment-authenticated internal API."""

    def __init__(self, coordinator_url: str | None = None, credential: str | None = None,
                 transport: httpx.AsyncBaseTransport | None = None):
        configured = os.environ.get("MODEL_QUOTA_COORDINATOR_URL") or os.environ.get("COORDINATOR_URL", "")
        self.url = (coordinator_url if coordinator_url is not None else configured).rstrip("/")
        self.credential = credential if credential is not None else os.environ.get("ENROLLMENT_TOKEN", "")
        self.transport = transport

    async def allow(self, provider: str, *, credential: str | None = None) -> bool:
        if PROVIDERS[provider]["requests_per_minute"] is None:
            return True
        return await self.reserve(provider, quota_identity(provider, credential))

    async def reserve(self, provider: str, identity: str, *, forwarded: bool = False) -> bool:
        if PROVIDERS[provider]["requests_per_minute"] is None:
            return True
        if not self.url or not self.credential:
            raise QuotaUnavailable("Shared provider admission is not configured")
        try:
            async with httpx.AsyncClient(timeout=10, transport=self.transport) as http:
                response = await http.post(f"{self.url}/internal/model-quota", json={"provider": provider, "identity": identity},
                                           headers={"Authorization": f"Bearer {self.credential}",
                                                    **({"X-Model-Quota-Forwarded": "1"} if forwarded else {})})
            response.raise_for_status()
            result = response.json()
            if type(result.get("allowed")) is not bool:
                raise ValueError
            return result["allowed"]
        except (httpx.HTTPError, ValueError, AttributeError):
            raise QuotaUnavailable("Shared provider admission is unavailable") from None


class QuotaTransport(httpx.AsyncBaseTransport):
    """Admit each physical SDK send, including retries inside a model SDK."""

    def __init__(self, provider: str, quota: RemoteQuota, transport: httpx.AsyncBaseTransport | None = None):
        if provider not in PROVIDERS:
            raise QuotaUnavailable("The configured model provider is unknown")
        self.provider, self.quota = provider, quota
        self.transport = transport or httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        try:
            scheme, _, credential = request.headers.get("Authorization", "").partition(" ")
            if scheme.lower() != "bearer" or not credential:
                raise QuotaUnavailable("Provider credentials are not configured")
            allowed = await self.quota.allow(self.provider, credential=credential)
        except QuotaUnavailable:
            raise httpx.ConnectError("Shared provider admission is unavailable", request=request) from None
        if not allowed:
            return httpx.Response(429, request=request, headers={"Retry-After": "1"},
                                  json={"error": {"message": "Shared provider capacity is in use", "type": "rate_limit"}})
        return await self.transport.handle_async_request(request)

    async def aclose(self):
        await self.transport.aclose()
