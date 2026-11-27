"""Token port — 256-bit opaque tokens and their digests, injected for tests."""

from __future__ import annotations

from typing import Protocol


class TokenSource(Protocol):
    def mint(self) -> str:
        """Return a fresh opaque token (>=256 bits of entropy in production)."""
        ...

    def digest(self, token: str) -> str:
        """Return a stable one-way digest used for storage/lookup."""
        ...

    def matches(self, token: str, digest: str) -> bool:
        """Constant-time comparison of a presented token with a stored digest."""
        ...


__all__ = ["TokenSource"]
