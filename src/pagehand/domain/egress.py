"""Egress classification — pure URL/address policy, one owner (A18/T-393).

Why: a browser is an SSRF primitive; scheme, userinfo and every resolved
address must be checked before a navigation is dispatched. DNS resolution is
I/O and lives behind a port; classification is pure and testable here.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from urllib.parse import SplitResult, urlsplit

from pagehand.domain.errors import ErrorCode, PageHandError

ALLOWED_SCHEMES = frozenset({"http", "https"})
METADATA_ADDRESSES = frozenset(
    {
        "169.254.169.254",
        "169.254.170.2",
        "100.100.100.200",
        "fd00:ec2::254",
    }
)
DENIED_HOSTNAMES = frozenset(
    {
        "localhost",
        "metadata",
        "metadata.google.internal",
        "instance-data",
        "instance-data.ec2.internal",
    }
)
_MAX_URL = 2_048


@dataclass(frozen=True, slots=True)
class EgressTarget:
    url: str
    scheme: str
    host: str
    port: int | None
    literal_ip: str | None


def blocked(reason: str, **details: object) -> PageHandError:
    payload: dict[str, object] = {"reason": reason}
    payload.update(details)
    return PageHandError(
        ErrorCode.POLICY_BLOCKED,
        "outbound URL is not allowed by the egress policy",
        details=payload,
    )


def parse_target(url: str) -> EgressTarget:
    candidate = _candidate(url)
    parts = urlsplit(candidate)
    scheme = _scheme(parts)
    _userinfo(parts)
    host = _host(parts)
    port = _port(parts)
    literal = _literal_ip(host)
    _hostname(host, literal)
    return EgressTarget(candidate, scheme, host, port, literal)


def _candidate(url: str) -> str:
    if not isinstance(url, str):
        raise blocked("url_invalid")
    candidate = url.strip()
    if not candidate or len(candidate) > _MAX_URL:
        raise blocked("url_invalid", max_chars=_MAX_URL)
    return candidate


def _scheme(parts: SplitResult) -> str:
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise blocked("scheme", scheme=scheme, allowed=sorted(ALLOWED_SCHEMES))
    return scheme


def _userinfo(parts: SplitResult) -> None:
    if parts.username is not None or parts.password is not None:
        raise blocked("userinfo")


def _host(parts: SplitResult) -> str:
    host = (parts.hostname or "").strip().rstrip(".")
    if not host:
        raise blocked("host_missing")
    return host


def _port(parts: SplitResult) -> int | None:
    try:
        return parts.port
    except ValueError as exc:
        raise blocked("port_invalid") from exc


def _hostname(host: str, literal: str | None) -> None:
    if literal is None and host.lower() in DENIED_HOSTNAMES:
        raise blocked("hostname", host=host)


def _literal_ip(host: str) -> str | None:
    try:
        return str(ipaddress.ip_address(host.strip("[]")))
    except ValueError:
        return None


def address_denied(address: str) -> str | None:
    """Return the denied class for one address, or None when it is public."""
    parsed = _parse_address(address)
    if parsed is None:
        return "unparseable"
    return _classify(parsed)


def _parse_address(address: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        parsed = ipaddress.ip_address(address.strip("[]"))
    except ValueError:
        return None
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        return parsed.ipv4_mapped
    return parsed


def _classify(parsed: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str | None:
    if str(parsed) in METADATA_ADDRESSES:
        return "metadata"
    if parsed.is_loopback:
        return "loopback"
    if isinstance(parsed, ipaddress.IPv4Address) and parsed.is_link_local:
        return "link_local"
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.is_link_local:
        return "link_local"
    if parsed.is_multicast:
        return "multicast"
    if parsed.is_reserved:
        return "reserved"
    if parsed.is_unspecified:
        return "unspecified"
    if parsed.is_private:
        return "private"
    return None


def deny_literal(target: EgressTarget) -> str | None:
    return None if target.literal_ip is None else address_denied(target.literal_ip)


__all__ = [
    "ALLOWED_SCHEMES",
    "DENIED_HOSTNAMES",
    "EgressTarget",
    "METADATA_ADDRESSES",
    "address_denied",
    "blocked",
    "deny_literal",
    "parse_target",
]
