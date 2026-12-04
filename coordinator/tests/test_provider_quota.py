"""Trusted stack roles and processes share one authoritative provider request window."""

import asyncio
import hashlib
import json
import os
import subprocess
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from coordinator.app import main
from coordinator.app.model_client import CoordinatorModel, ModelError as CoordinatorModelError
from coordinator.app.provider_quota import ProviderQuota
from coordinator.tests.test_group_access import client
from representative.models.client import ModelClient, ModelError
from shared.models.quota import QuotaTransport, QuotaUnavailable, RemoteQuota, model_provider, quota_identity

NEEDS_STORE = pytest.mark.skipif(not os.environ.get("FIRESTORE_EMULATOR_HOST"), reason="needs the Firestore emulator")
NVIDIA = "nvidia/nemotron-3.5-super-vl-120b-a12b"


@pytest.fixture(autouse=True)
def isolated_config(monkeypatch):
    monkeypatch.delenv("MODEL_QUOTA_COORDINATOR_URL", raising=False)
    monkeypatch.setenv("NVIDIA_BASE_URL", "https://nvidia.invalid/v1")
    monkeypatch.setenv("NVIDIA_API_KEY", "simulated-provider-key")
    monkeypatch.setattr(main, "settings", replace(main.settings, enrollment_token="simulated-enrollment-key"))


def test_quota_identity_tracks_credential_and_provider_without_splitting_endpoint_aliases(monkeypatch):
    identity = quota_identity("nvidia")
    monkeypatch.setenv("NVIDIA_BASE_URL", "https://NVIDIA.invalid/v1/")
    assert quota_identity("nvidia") == identity
    monkeypatch.setenv("NVIDIA_API_KEY", "different-key")
    assert quota_identity("nvidia") != identity


def test_model_provider_uses_endpoint_metadata_and_requires_consistent_known_configuration(monkeypatch):
    monkeypatch.setenv("ALT_MODEL_BASE", "https://integrate.api.nvidia.com/v1")
    config = {"name": "openai/unregistered-model", "base_url_env": "ALT_MODEL_BASE", "key_env": "ALT_KEY"}
    assert model_provider(config) == "nvidia"
    with pytest.raises(QuotaUnavailable):
        model_provider({**config, "provider": "nebius"})
    monkeypatch.setenv("ALT_MODEL_BASE", "https://private-proxy.invalid/v1")
    with pytest.raises(QuotaUnavailable):
        model_provider(config)
    assert model_provider({**config, "provider": "nvidia"}) == "nvidia"


def test_alias_credentials_reserve_the_actual_key_bucket_without_transmitting_the_key():
    requests = []

    def authority(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"allowed": False})

    async def scenario():
        quota = RemoteQuota("http://authority.invalid", "enrollment-key", httpx.MockTransport(authority))
        assert not await quota.allow("nvidia", credential="aliased-provider-key")
    asyncio.run(scenario())
    assert requests == [{"provider": "nvidia", "identity": quota_identity("nvidia", "aliased-provider-key")}]
    assert requests[0]["identity"] != quota_identity("nvidia")
    assert "aliased-provider-key" not in json.dumps(requests)


def test_remote_admission_sends_no_provider_key_or_private_content_and_requires_valid_authority():
    requests = []

    def authority(request):
        requests.append(json.loads(request.content))
        assert request.headers["authorization"] == "Bearer enrollment-key"
        return httpx.Response(200, json={"allowed": True})

    async def scenario():
        quota = RemoteQuota("http://authority.invalid", "enrollment-key", httpx.MockTransport(authority))
        assert await quota.allow("nvidia")
        with pytest.raises(QuotaUnavailable):
            await RemoteQuota("", "").allow("nvidia")
        bad = RemoteQuota("http://authority.invalid", "enrollment-key", httpx.MockTransport(
            lambda request: httpx.Response(200, json={"allowed": "yes"})))
        with pytest.raises(QuotaUnavailable):
            await bad.allow("nvidia")
    asyncio.run(scenario())
    assert requests == [{"provider": "nvidia", "identity": quota_identity("nvidia")}]
    assert "simulated-provider-key" not in json.dumps(requests)


def test_role_clients_fail_closed_before_provider_dispatch_when_authority_is_missing():
    sends = []

    def provider(request):
        sends.append(request)
        raise AssertionError("quota authority is unavailable")

    async def scenario():
        unavailable = RemoteQuota("", "")
        owner = ModelClient([NVIDIA], transport=httpx.MockTransport(provider), quota=unavailable)
        planner = CoordinatorModel([NVIDIA], transport=httpx.MockTransport(provider), quota=unavailable)
        try:
            with pytest.raises(ModelError, match="quota_unavailable"):
                await owner.complete([], [])
            with pytest.raises(CoordinatorModelError, match="quota_unavailable"):
                await planner.complete_json([], {"type": "object"}, {})
        finally:
            await owner.close()
            await planner.close()
    asyncio.run(scenario())
    assert sends == []


def test_transport_admits_every_sdk_send_and_never_dispatches_a_denied_request():
    class Quota:
        calls = 0

        async def allow(self, provider, *, credential=None):
            self.calls += 1
            return self.calls <= 2

    sends = []
    quota = Quota()

    def provider(request):
        sends.append(request)
        return httpx.Response(503)

    async def scenario():
        async with httpx.AsyncClient(transport=QuotaTransport("nvidia", quota, httpx.MockTransport(provider)),
                                     headers={"Authorization": "Bearer simulated-provider-key"}) as http:
            assert (await http.post("https://nvidia.invalid/v1/chat/completions")).status_code == 503
            assert (await http.post("https://nvidia.invalid/v1/chat/completions")).status_code == 503
            assert (await http.post("https://nvidia.invalid/v1/chat/completions")).status_code == 429
    asyncio.run(scenario())
    assert quota.calls == 3 and len(sends) == 2


def test_isolated_run_retains_the_common_authority_before_overriding_its_coordinator(monkeypatch):
    from experiments import m5a_planning
    monkeypatch.setattr(m5a_planning, "dotenv_values", lambda path: {})
    monkeypatch.setenv("COORDINATOR_URL", "http://common-authority.invalid")
    env = m5a_planning.environment({"project": "isolated-project", "emulator": "127.0.0.1:8086",
                                    "coordinator_url": "http://isolated-coordinator.invalid"})
    assert env["COORDINATOR_URL"] == "http://isolated-coordinator.invalid"
    assert env["MODEL_QUOTA_COORDINATOR_URL"] == "http://common-authority.invalid"
    assert env["GCP_PROJECT_ID"] == "isolated-project" and env["FIRESTORE_EMULATOR_HOST"] == "127.0.0.1:8086"


def test_quota_keeps_submillisecond_commits_for_the_complete_window_and_migrates_rounded_history(monkeypatch):
    from coordinator.app import provider_quota
    monkeypatch.setattr(provider_quota, "async_transactional", lambda operation: operation)
    base = datetime(2030, 1, 7, tzinfo=timezone.utc)

    async def reserve(saved, committed_at, read_at):
        writes = []
        snapshot = SimpleNamespace(exists=True, update_time=committed_at, read_time=read_at, to_dict=lambda: saved)

        class Ref:
            async def get(self, **kwargs):
                return snapshot

        ref = Ref()
        tx = SimpleNamespace(set=lambda target, value: writes.append(value))
        db = SimpleNamespace(collection=lambda name: SimpleNamespace(document=lambda identity: ref), transaction=lambda: tx)
        return await ProviderQuota(db).reserve("nvidia", "simulated-identity"), writes

    async def scenario():
        read_at = base + timedelta(seconds=60, microseconds=500)
        # Forty commits within one millisecond remain in use after the rounded millisecond expires.
        exact = {"sent": [base + timedelta(microseconds=600)] * 39}
        allowed, writes = await reserve(exact, base + timedelta(microseconds=900), read_at)
        assert not allowed and writes == []
        allowed, _ = await reserve(exact, base + timedelta(microseconds=900), base + timedelta(seconds=60, milliseconds=2))
        assert allowed

        # Historical rounded times are upper-bounded once; the last commit comes from document metadata.
        legacy = {"sent": [base] * 39, "latest": base + timedelta(milliseconds=100)}
        allowed, writes = await reserve(legacy, base + timedelta(milliseconds=100, microseconds=900), read_at)
        assert not allowed and writes == []
        legacy["sent"].pop()
        allowed, [migrated] = await reserve(legacy, base + timedelta(milliseconds=100, microseconds=900), read_at)
        assert allowed and "latest" not in migrated
        assert migrated["sent"][:38] == [base + timedelta(milliseconds=1)] * 38
        assert migrated["sent"][-1] == base + timedelta(milliseconds=100, microseconds=900)
        # A later reservation does not repeatedly add a millisecond to the migrated history.
        allowed, [next_record] = await reserve(migrated, read_at + timedelta(microseconds=50),
                                               base + timedelta(seconds=60, milliseconds=2))
        assert allowed and len(next_record["sent"]) == 2
    asyncio.run(scenario())


@NEEDS_STORE
def test_two_roles_and_a_separate_process_share_one_window(client):
    async def scenario():
        db = client.app.state.db
        owner, intake = ProviderQuota(db), ProviderQuota(db)
        admissions = []
        for _ in range(24):
            admissions += [await owner.allow("nvidia"), await intake.allow("nvidia")]
        assert sum(admissions) == 40
        return db.project
    project = client.portal.call(scenario)
    script = """import asyncio, sys
from google.cloud.firestore import AsyncClient
from coordinator.app.provider_quota import ProviderQuota
async def run():
    db = AsyncClient(project=sys.argv[1])
    try: print(await ProviderQuota(db).allow('nvidia'))
    finally: db.close()
asyncio.run(run())
"""
    result = subprocess.run([sys.executable, "-c", script, project], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "False"


@NEEDS_STORE
def test_expired_capacity_is_reusable_and_other_credentials_have_their_own_window(client):
    async def scenario():
        db = client.app.state.db
        identity = quota_identity("nvidia")
        old = datetime.now(timezone.utc) - timedelta(seconds=61)
        await db.collection("provider_quotas").document(identity).set({"sent": [old] * 39, "latest": old})
        assert await ProviderQuota(db).allow("nvidia")
        assert await ProviderQuota(db).reserve("nvidia", hashlib.sha256(b"another-key").hexdigest())
    client.portal.call(scenario)


@NEEDS_STORE
def test_internal_admission_requires_enrollment_auth_and_refuses_forwarding_cycles(client, monkeypatch):
    payload = {"provider": "nvidia", "identity": quota_identity("nvidia")}
    assert client.post("/internal/model-quota", json=payload).status_code == 401
    assert client.post("/internal/model-quota", headers={"Authorization": "Bearer a-token"}, json=payload).status_code == 401
    headers = {"Authorization": "Bearer simulated-enrollment-key"}
    assert client.post("/internal/model-quota", headers=headers, json=payload).json() == {"allowed": True}
    monkeypatch.setenv("MODEL_QUOTA_COORDINATOR_URL", "http://another-authority.invalid")
    headers["X-Model-Quota-Forwarded"] = "1"
    assert client.post("/internal/model-quota", headers=headers, json=payload).status_code == 503


@NEEDS_STORE
def test_simultaneous_roles_reserve_only_the_remaining_slot(client):
    async def scenario():
        db = client.app.state.db
        current = datetime.now(timezone.utc)
        await db.collection("provider_quotas").document(quota_identity("nvidia")).set({
            "sent": [current] * 38, "latest": current})
        first, second = ProviderQuota(db), ProviderQuota(db)
        assert sorted(await asyncio.gather(first.allow("nvidia"), second.allow("nvidia"))) == [False, True]
    client.portal.call(scenario)


@NEEDS_STORE
def test_real_role_adapters_share_the_internal_authority_before_inference(client):
    async def scenario():
        db = client.app.state.db
        current = datetime.now(timezone.utc)
        await db.collection("provider_quotas").document(quota_identity("nvidia")).set({
            "sent": [current] * 38, "latest": current})
        remote = RemoteQuota("http://authority.invalid", "simulated-enrollment-key", httpx.ASGITransport(app=main.app))
        sent = []

        def provider(request):
            sent.append(request)
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}]})

        owner = ModelClient([NVIDIA], transport=httpx.MockTransport(provider), quota=remote)
        intake = ModelClient([NVIDIA], transport=httpx.MockTransport(provider), quota=remote, purpose="intake")
        planner = CoordinatorModel([NVIDIA], transport=httpx.MockTransport(provider), quota=ProviderQuota(db))
        try:
            await owner.complete([], [])
            with pytest.raises(ModelError, match="paced"):
                await intake.complete([], [])
            with pytest.raises(CoordinatorModelError, match="paced"):
                await planner.complete_json([], {"type": "object"}, {})
        finally:
            await owner.close()
            await intake.close()
            await planner.close()
        assert len(sent) == 1
    client.portal.call(scenario)
