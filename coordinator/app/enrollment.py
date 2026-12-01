"""Enrolling a new owner: the owner record and the agent record that points the coordinator at the owner's
representative. Only the holder of the enrollment credential reaches this; see `auth.verify_enrollment`."""

import ipaddress
import re
from urllib.parse import urlsplit

from fastapi import HTTPException
from google.api_core.exceptions import AlreadyExists
from google.cloud.firestore import AsyncClient
from google.cloud.firestore_v1 import FieldFilter

from coordinator.app.a2a_client import enrolled_endpoint

INTERNAL_NAMES = ("localhost", "metadata.google.internal")
INTERNAL_SUFFIXES = (".localhost", ".local", ".internal")


def agent_id(owner_id: str) -> str:
    return f"rep-{owner_id}"


def _legacy_ipv4(host: str) -> ipaddress.IPv4Address | None:
    """The address a resolver reads `host` as under the classic inet_aton rules (1 to 4 parts, each decimal,
    0x hex or leading-zero octal, the last part filling the remaining bytes), or None if it is not that form."""
    parts = host.split(".")
    if not 1 <= len(parts) <= 4:
        return None
    numbers = []
    for part in parts:
        try:
            if re.fullmatch(r"0[xX][0-9a-fA-F]*", part):
                numbers.append(int(part[2:] or "0", 16))
            elif re.fullmatch(r"0[0-7]*", part):
                numbers.append(int(part, 8))
            elif re.fullmatch(r"[1-9][0-9]*", part):
                numbers.append(int(part))
            else:
                return None
        except ValueError:
            return None
    *head, last = numbers
    if any(n > 255 for n in head) or last >= 256 ** (5 - len(parts)):
        return None
    value = last
    for position, n in enumerate(head):
        value |= n << (8 * (3 - position))
    return ipaddress.IPv4Address(value)


def _address(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return _legacy_ipv4(host)
    return address.ipv4_mapped or address if address.version == 6 else address


def agent_url_error(url: str, allow_local: bool) -> str | None:
    """Why this A2A URL cannot be enrolled, or None. The host is judged as written and is never resolved, so a
    public DNS name that points at a private address passes here; later calls stay pinned to the enrolled origin
    by `enrolled_endpoint`. A host that is an IPv6 literal or an IPv4 address in any classic form (decimal, hex,
    octal, shortened, trailing dot) must be a global address, and a leading-zero part is refused as ambiguous.
    Names such as `localhost`, `*.localhost`, `*.local`, `*.internal` and the metadata host are refused.
    `allow_local` (development only) permits http and loopback or private addresses."""
    parts = urlsplit(url)
    host = parts.hostname
    if parts.scheme not in ("http", "https") or not host or not enrolled_endpoint(url, url):
        return "must be an http(s) URL without credentials, query, fragment, or dot segments"
    if allow_local:
        return None
    if parts.scheme != "https":
        return "must use https"
    name = host.rstrip(".")
    address = _address(name)
    if address is not None:
        if re.search(r"(^|\.)0[0-9]", name):
            return "must not use a leading-zero address, which resolvers read differently"
        return None if address.is_global else "must not point at an internal address"
    if name in INTERNAL_NAMES or name.endswith(INTERNAL_SUFFIXES) or not re.search(r"[a-z]", name.rsplit(".", 1)[-1]):
        return "must not point at an internal host"
    return None


async def enroll(db: AsyncClient, owner_id: str, name: str, simulated: bool, owner_token_hash: str, a2a_url: str,
                 coordinator_token: str, allow_local: bool):
    error = agent_url_error(a2a_url, allow_local)
    if error:
        raise HTTPException(422, f"a2a_url {error}")
    batch = db.batch()
    batch.create(db.collection("owners").document(owner_id),
                 {"name": name, "token_hash": owner_token_hash, "simulated": simulated})
    batch.create(db.collection("agents").document(agent_id(owner_id)),
                 {"owner_id": owner_id, "a2a_url": a2a_url, "coordinator_token": coordinator_token})
    try:
        await batch.commit()
    except AlreadyExists:
        raise HTTPException(409, f"{owner_id!r} is already enrolled") from None


async def remove(db: AsyncClient, owner_id: str):
    """Undoes an enrollment that never became an account. An owner that is in a group is refused."""
    owner = db.collection("owners").document(owner_id)
    if not (await owner.get()).exists:
        raise HTTPException(404, f"{owner_id!r} is not enrolled")
    if await db.collection("groups").where(filter=FieldFilter("member_owner_ids", "array_contains", owner_id)).limit(1).get():
        raise HTTPException(409, f"{owner_id!r} is in a group")
    batch = db.batch()
    batch.delete(db.collection("agents").document(agent_id(owner_id)))
    batch.delete(owner)
    await batch.commit()
