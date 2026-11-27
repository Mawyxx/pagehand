"""Process-keyed dispatch digests — one owner for claim fingerprints (ADR 0052).

Why: a durable unsalted hash of a short secret is a brute-force oracle. The key
is generated once per process and never persisted; the digest carries only a
key id so a restart can distinguish "another process key" from "another value".
"""

from __future__ import annotations

import secrets

from pagehand.domain.dispatch import is_keyed_digest, keyed_digest, same_digest_key

_DIGEST_KEY = secrets.token_bytes(32)
_DIGEST_KEY_ID = secrets.token_hex(8)


def digest_payload(payload: object) -> str:
    """Canonical digest for a dispatch payload under this process key."""
    return keyed_digest(payload, key=_DIGEST_KEY, key_id=_DIGEST_KEY_ID)


def digest_comparable(stored: str) -> bool:
    """A stored digest is comparable only in the key space that produced it."""
    return not is_keyed_digest(stored) or same_digest_key(stored, key_id=_DIGEST_KEY_ID)


__all__ = ["digest_comparable", "digest_payload"]
