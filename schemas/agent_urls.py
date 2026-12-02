"""URL rules for an enrolled agent's A2A endpoint, shared by the coordinator and the representative service."""

import ipaddress
import re
from urllib.parse import unquote, urlsplit

INTERNAL_NAMES = ("localhost", "metadata.google.internal")
INTERNAL_SUFFIXES = (".localhost", ".local", ".internal")


def enrolled_endpoint(endpoint: str, enrolled: str) -> bool:
    try:
        target, base = urlsplit(endpoint), urlsplit(enrolled)
        def origin(url):
            return url.scheme.lower(), url.hostname, url.port or (443 if url.scheme.lower() == "https" else 80)
        if target.username or target.password or target.query or target.fragment or origin(target) != origin(base):
            return False
        path = unquote(target.path)
        if any(part in (".", "..") for part in path.split("/")) or "\\" in path:
            return False
        root = unquote(base.path).rstrip("/")
        return path == root or path.startswith(root + "/")
    except ValueError:
        return False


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
