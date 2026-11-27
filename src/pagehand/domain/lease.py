"""Lease value rules — mode, TTL bounds and expiry (no registry state here).

Why: a second writer on one browser session interleaves clicks. The registry in
application owns the maps; this module owns the invariants so both the registry
and its tests agree on TTL bounds and expiry.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from pagehand.domain.errors import ErrorCode, PageHandError

READ_TTL_MS = 60_000
WRITE_TTL_MS = 30_000
MAX_TTL_MS = 300_000


class LeaseMode(StrEnum):
    READ = "read"
    WRITE = "write"


@dataclass(frozen=True, slots=True)
class Lease:
    lease_id: str
    session_id: str
    owner_id: str
    mode: LeaseMode
    ttl_ms: int
    expires_ms: int

    def expired(self, now_ms: int) -> bool:
        return now_ms >= self.expires_ms

    def renewed(self, now_ms: int, ttl_ms: int) -> Lease:
        return replace(self, ttl_ms=ttl_ms, expires_ms=now_ms + ttl_ms)

    def payload(self) -> dict[str, object]:
        return {
            "lease_id": self.lease_id,
            "session_id": self.session_id,
            "owner_id": self.owner_id,
            "mode": self.mode.value,
            "ttl_ms": self.ttl_ms,
            "expires_at": self.expires_ms,
        }


def lease_ttl(ttl_ms: int | None, default_ms: int, *, max_ms: int = MAX_TTL_MS) -> int:
    value = default_ms if ttl_ms is None else ttl_ms
    if not isinstance(value, int) or isinstance(value, bool):
        raise _invalid("ttl_ms", "integer required")
    if value <= 0 or value > max_ms:
        raise _invalid("ttl_ms", f"1..{max_ms}")
    return value


def require_owner(owner_id: str) -> str:
    if not isinstance(owner_id, str) or not owner_id.strip():
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "lease owner is required",
            details={"param": "owner_id"},
        )
    return owner_id


def _invalid(field_name: str, reason: str) -> PageHandError:
    return PageHandError(
        ErrorCode.TOOL_ACTION_INVALID,
        "lease parameter is out of range",
        details={"param": field_name, "reason": reason},
    )
