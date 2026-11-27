"""Route redirect target guard — DNS + origin policy at add and apply time.

Why: ``domain.route_policy.validate_target`` is pure and can only reject a
literal IP. A hostname that resolves to ``169.254.169.254`` bypasses a
literal-only check, so a redirect rule is an SSRF primitive. This owner resolves
the target through the one ``EgressGuard`` (same ``address_denied`` policy as
navigation) and restricts absolute redirects to an explicitly allowlisted origin
(or the request's own origin at apply time) when DNS proof is unavailable.

A relative target (``/path``) is same-origin by definition and needs no DNS
proof. A cross-origin absolute target is refused before it reaches the store so
a tool argument can never widen egress (A18/T-895).
"""

from __future__ import annotations

from collections.abc import Sequence
from urllib.parse import urlsplit

from pagehand.application.egress import EgressGuard
from pagehand.domain.egress import EgressTarget, deny_literal, parse_target
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secret import normalize_origin


class RouteTargetGuard:
    def __init__(
        self,
        egress: EgressGuard | None,
        *,
        allowed_origins: Sequence[str] = (),
    ) -> None:
        self._egress = egress
        self._origins = tuple(normalize_origin(item) for item in allowed_origins)

    @property
    def allowed_origins(self) -> tuple[str, ...]:
        return self._origins

    async def check(
        self,
        target: str,
        *,
        current_url: str | None = None,
        action: str = "route_redirect",
    ) -> None:
        """Resolve and authorize one redirect target; raise before any dispatch."""
        if target.startswith("/"):
            return
        parsed = parse_target(target)
        reason = deny_literal(parsed)
        if reason is not None:
            raise _blocked(reason, parsed, action)
        origin = _origin(parsed)
        allowed = origin in self._origins
        if not allowed and not _same_origin(parsed, current_url):
            raise _origin_denied(origin, self._origins, action)
        if self._egress is not None:
            await self._egress.check(target, action=action)
            return
        if not allowed:
            # No resolver is wired: an explicit operator allowlist is the
            # compensating control for a cross-origin absolute target.
            raise _blocked("dns_unverified", parsed, action)


def _origin(parsed: EgressTarget) -> str:
    port = f":{parsed.port}" if parsed.port is not None else ""
    return normalize_origin(f"{parsed.scheme}://{parsed.host}{port}")


def _same_origin(parsed: EgressTarget, current_url: str | None) -> bool:
    if current_url is None:
        return False
    try:
        current = parse_target(current_url)
    except PageHandError:
        return False
    return _origin(parsed) == _origin(current)


def _blocked(reason: str, parsed: EgressTarget, action: str) -> PageHandError:
    return PageHandError(
        ErrorCode.POLICY_BLOCKED,
        "redirect target is not allowed by the egress policy",
        details={"reason": reason, "host": parsed.host, "action": action},
    )


def _origin_denied(origin: str, allowed: tuple[str, ...], action: str) -> PageHandError:
    return PageHandError(
        ErrorCode.ORIGIN_NOT_ALLOWED,
        "redirect target origin is not allowlisted",
        details={"origin": origin, "allowed": list(allowed), "action": action},
    )


def host_of(target: str) -> str:
    """Bounded host label for an audit row; never the full URL."""
    try:
        return (urlsplit(target).hostname or "")[:253]
    except ValueError:
        return ""


__all__ = ["RouteTargetGuard", "host_of"]
