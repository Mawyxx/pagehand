"""Dispatch record — durable, value-free truth for a claimed side effect.

Why: the adapter (SQLite) and the application ledger must agree on one row
shape. The record stores a stable key, a digest and a status; it never stores
the values that were dispatched (T-369/T-395, ADR 0041).

The digest is a keyed HMAC, not a bare hash: a persisted unsalted hash of a
short OTP is a brute-force oracle (ADR 0052). The key is process-only and never
persisted; the digest carries only a key id so a restart can tell "different
process key" from "different values".
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

DIGEST_KEY_ID_LEN = 16
DIGEST_HEX_LEN = 64

CLAIMED = "claimed"
COMMITTED = "committed"
RELEASED = "released"


class ClaimOutcome(StrEnum):
    NEW = "new"
    EXISTING = "existing"
    IN_FLIGHT = "in_flight"


@dataclass(frozen=True, slots=True)
class DispatchRecord:
    dispatch_id: str
    key: str
    digest: str
    session_id: str
    state: str
    outcome: str | None
    dispatched: bool
    revision_before: str | None
    revision_after: str | None
    diff: dict[str, int]
    created_ms: int
    updated_ms: int


def keyed_digest(payload: Any, *, key: bytes, key_id: str) -> str:
    """HMAC-SHA256 over the canonical payload; the key id names the process key."""
    if not key or len(key_id) != DIGEST_KEY_ID_LEN:
        raise ValueError("digest key and key id are required")
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    mac = hmac.new(key, raw.encode("utf-8"), hashlib.sha256).hexdigest()
    return (key_id + mac)[:DIGEST_HEX_LEN]


def is_keyed_digest(value: str) -> bool:
    """True only for this module's keyed format (64 hex chars)."""
    return len(value) == DIGEST_HEX_LEN and all(char in "0123456789abcdef" for char in value)


def same_digest_key(stored: str, *, key_id: str) -> bool:
    """A stored keyed digest can be compared only when its key id matches ours."""
    return is_keyed_digest(stored) and stored.startswith(key_id)


class DispatchConflict(Exception):
    """A concurrent writer already owns the active key."""


__all__ = [
    "CLAIMED",
    "COMMITTED",
    "DIGEST_HEX_LEN",
    "DIGEST_KEY_ID_LEN",
    "RELEASED",
    "ClaimOutcome",
    "DispatchConflict",
    "DispatchRecord",
    "is_keyed_digest",
    "keyed_digest",
    "same_digest_key",
]
