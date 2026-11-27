"""Host resolution port — resolve-then-check all addresses (anti-rebinding)."""

from __future__ import annotations

from typing import Protocol


class HostResolver(Protocol):
    async def resolve(self, host: str) -> tuple[str, ...]:
        """Return every A/AAAA address for `host`; empty means unresolved."""
        ...


__all__ = ["HostResolver"]
