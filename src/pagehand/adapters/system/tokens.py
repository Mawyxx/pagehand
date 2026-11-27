"""Production token source — 256-bit URL-safe tokens, digest-only at rest."""

from __future__ import annotations

import hashlib
import hmac
import secrets

TOKEN_BYTES = 32


class SecretsTokenSource:
    name = "secrets"

    def mint(self) -> str:
        # token_urlsafe(32) carries exactly 256 bits of entropy.
        return secrets.token_urlsafe(TOKEN_BYTES)

    def digest(self, token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def matches(self, token: str, digest: str) -> bool:
        return hmac.compare_digest(self.digest(token), digest)


def token_entropy_bits(token: str) -> int:
    """Diagnostic helper used by the token-shape test (not a verifier)."""
    return len(token) * 6


__all__ = ["TOKEN_BYTES", "SecretsTokenSource", "token_entropy_bits"]
