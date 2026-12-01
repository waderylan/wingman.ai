"""Creates one account's records: the Nextcloud user, the coordinator enrollment (owner and agent records, made
through the coordinator's enrollment endpoint), and the state directory. Sign-up and infra/local/seed.py both call it.

The account row is written last, so a failure at any step leaves nothing that can sign in. Every resource is
undone as soon as it can exist, including one whose creation call failed without a clear answer, so a retry
starts clean. A name that already has an account, a Nextcloud user, a coordinator enrollment, or a state
directory with anything in it is refused as taken, never taken over. An empty state directory is the trace of
a sign-up that stopped before writing anything and is reused.
"""

import hashlib
import json
import logging
import os
import secrets
import shutil
from pathlib import Path

import httpx

from representative.accounts import Accounts, Taken
from representative.schemas import validation_errors
from representative.tools.nextcloud import NextcloudAccount

log = logging.getLogger(__name__)

OCS_HEADERS = {"OCS-APIRequest": "true", "Accept": "application/json"}
ADMIN_TIMEOUT = 60  # deleting a user with data can take longer than the httpx default of 5 s


class NextcloudAdmin:
    def __init__(self, url: str, admin_user: str, admin_password: str):
        self.url = url
        self.users = f"{url.rstrip('/')}/ocs/v2.php/cloud/users"
        self.admin = (admin_user, admin_password)

    def create_user(self, user: str, display_name: str) -> NextcloudAccount:
        existing = httpx.get(f"{self.users}/{user}", auth=self.admin, headers=OCS_HEADERS, timeout=ADMIN_TIMEOUT)
        if existing.status_code == 200:
            raise Taken(user)
        if existing.status_code != 404:
            existing.raise_for_status()
        login_password = secrets.token_urlsafe(12)
        try:
            httpx.post(self.users, auth=self.admin, headers=OCS_HEADERS, timeout=ADMIN_TIMEOUT,
                       data={"userid": user, "password": login_password, "displayName": display_name}).raise_for_status()
            response = httpx.get(f"{self.url.rstrip('/')}/ocs/v2.php/core/getapppassword", auth=(user, login_password),
                                 headers=OCS_HEADERS, timeout=ADMIN_TIMEOUT)
            response.raise_for_status()
            return NextcloudAccount(self.url, user, response.json()["ocs"]["data"]["apppassword"])
        except BaseException:
            try:  # the user may exist although the call that made it failed; it did not exist before this call
                self.delete_user(user)
            except Exception:
                log.exception("could not remove Nextcloud user %s after a failed sign-up; remove it by hand", user)
            raise

    def delete_user(self, user: str):
        response = httpx.delete(f"{self.users}/{user}", auth=self.admin, headers=OCS_HEADERS, timeout=ADMIN_TIMEOUT)
        if response.status_code != 404:
            response.raise_for_status()


class Unconfirmed(Exception):
    """The coordinator may have enrolled the owner although no clear answer came back."""


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class CoordinatorEnrollment:
    """The coordinator's enrollment endpoint, called with the enrollment credential."""

    def __init__(self, coordinator_url: str, credential: str):
        self.url = f"{coordinator_url.rstrip('/')}/api/enrollments"
        self.headers = {"Authorization": f"Bearer {credential}"}

    def enroll(self, owner_id: str, name: str, simulated: bool, owner_token: str, a2a_url: str, coordinator_token: str):
        try:
            response = httpx.post(self.url, headers=self.headers, timeout=ADMIN_TIMEOUT, json={
                "owner_id": owner_id, "name": name, "simulated": simulated, "owner_token_hash": token_hash(owner_token),
                "a2a_url": a2a_url, "coordinator_token": coordinator_token})
        except httpx.TransportError as exc:
            raise Unconfirmed(owner_id) from exc
        if response.status_code == 409:
            raise Taken(owner_id)
        if response.status_code >= 500:
            raise Unconfirmed(owner_id)
        response.raise_for_status()

    def remove(self, owner_id: str):
        """The coordinator refuses an owner that is in a group; an owner that is not enrolled is already removed."""
        response = httpx.delete(f"{self.url}/{owner_id}", headers=self.headers, timeout=ADMIN_TIMEOUT)
        if response.status_code != 404:
            response.raise_for_status()


class Provisioner:
    def __init__(self, state_root: Path, a2a_url: str, nextcloud: NextcloudAdmin, coordinator: CoordinatorEnrollment,
                 accounts: Accounts):
        self.state_root = state_root
        self.a2a_url = a2a_url.rstrip("/")
        self.nextcloud = nextcloud
        self.coordinator = coordinator
        self.accounts = accounts

    @classmethod
    def from_environment(cls, state_root: Path, a2a_url: str, coordinator_url: str, accounts: Accounts) -> "Provisioner":
        """Nextcloud from NEXTCLOUD_* and the coordinator enrollment credential from ENROLLMENT_TOKEN."""
        nextcloud = NextcloudAdmin(os.environ.get("NEXTCLOUD_URL") or "http://127.0.0.1:8080",
                                   os.environ.get("NEXTCLOUD_ADMIN_USER", ""), os.environ.get("NEXTCLOUD_ADMIN_PASSWORD", ""))
        return cls(state_root, a2a_url, nextcloud,
                   CoordinatorEnrollment(coordinator_url, os.environ.get("ENROLLMENT_TOKEN", "")), accounts)

    def agent_url(self, owner_id: str) -> str:
        return f"{self.a2a_url}/a2a/{owner_id}"

    def create(self, profile: dict, password: str, populate=None):
        """Provisions a new account for a profile (profile.schema). `populate(state_dir, nextcloud_account)`
        loads starting records before the account can sign in."""
        errors = validation_errors("persona-profile.schema.json", profile)
        if errors:
            raise ValueError(f"profile is invalid: {errors}")
        owner_id, name = profile["id"], profile["name"]
        state_dir = self.state_root / owner_id
        undo = []
        try:
            if self.accounts.get(owner_id):
                raise Taken(owner_id)
            if state_dir.exists() and any(state_dir.iterdir()):
                raise Taken(owner_id)
            state_dir.mkdir(parents=True, exist_ok=True)
            undo.append(lambda: shutil.rmtree(state_dir))
            account = self.nextcloud.create_user(owner_id, f"{name} (simulated)" if profile["simulated"] else name)
            undo.append(lambda: self.nextcloud.delete_user(owner_id))
            credentials = {"owner_token": secrets.token_urlsafe(32), "coordinator_token": secrets.token_urlsafe(32),
                           "nextcloud": {"url": account.url, "user": account.user, "app_password": account.app_password}}
            (state_dir / "credentials.json").write_text(json.dumps(credentials, indent=2), encoding="utf-8")
            try:
                self.coordinator.enroll(owner_id, name, profile["simulated"], credentials["owner_token"],
                                        self.agent_url(owner_id), credentials["coordinator_token"])
            except Unconfirmed:
                undo.append(lambda: self.coordinator.remove(owner_id))
                raise
            undo.append(lambda: self.coordinator.remove(owner_id))
            (state_dir / "profile.json").write_text(json.dumps(profile, indent=2), encoding="utf-8")
            (state_dir / "preferences.json").write_text(json.dumps({"revision": 1, "preferences": []}, indent=2),
                                                        encoding="utf-8")
            (state_dir / "grants.json").write_text("{}", encoding="utf-8")
            if populate:
                populate(state_dir, account)
            self.accounts.add(owner_id, name, profile["timezone"], password)
        except BaseException:
            self._undo(owner_id, undo)
            raise

    def remove(self, owner_id: str):
        """Undoes `create` for an account whose runtime could not start; the runtime must not be running."""
        self._undo(owner_id, [lambda: shutil.rmtree(self.state_root / owner_id), lambda: self.nextcloud.delete_user(owner_id),
                              lambda: self.coordinator.remove(owner_id), lambda: self.accounts.remove(owner_id)])

    @staticmethod
    def _undo(owner_id: str, steps: list):
        """Runs the steps newest first; one that fails is logged and the rest still run."""
        for step in reversed(steps):
            try:
                step()
            except Exception:
                log.exception("could not undo a step of creating %s; remove it by hand", owner_id)
