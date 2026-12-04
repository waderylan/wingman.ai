"""One Firestore request window per provider credential across all instances."""

from datetime import timedelta
import os

from google.cloud.firestore import async_transactional

from shared.models.catalog import PROVIDERS
from shared.models.quota import RemoteQuota, quota_identity


def configured_quota(db):
    """Isolated coordinators use the same authority as every other holder of the credential."""
    remote = os.environ.get("MODEL_QUOTA_COORDINATOR_URL", "").rstrip("/")
    return RemoteQuota(remote) if remote else ProviderQuota(db)


class ProviderQuota:
    def __init__(self, db):
        self.db = db

    async def allow(self, provider: str) -> bool:
        if PROVIDERS[provider]["requests_per_minute"] is None:
            return True
        return await self.reserve(provider, quota_identity(provider))

    async def reserve(self, provider: str, identity: str) -> bool:
        """Reserve before inference; an uncertain acknowledgment retains its reservation."""
        limit = PROVIDERS[provider]["requests_per_minute"]
        if limit is None:
            return True
        ref = self.db.collection("provider_quotas").document(identity)

        @async_transactional
        async def run(tx):
            snapshot = await ref.get(transaction=tx)
            current = snapshot.read_time
            saved = snapshot.to_dict() or {}
            previous = saved.get("sent", [])
            if "latest" in saved:
                # Legacy request-time values round down to milliseconds; retain an upper bound once.
                previous = [at + timedelta(milliseconds=1) for at in previous]
            if snapshot.exists:
                previous = [*previous, snapshot.update_time]
            window = [at for at in previous if at >= current - timedelta(seconds=60)]
            if len(window) >= limit:
                return False
            # This document's update_time represents the new reservation after its commit.
            tx.set(ref, {"provider": provider, "sent": window})
            return True

        return await run(self.db.transaction())
