"""Timer port — deterministic scheduling without sleeps in application code."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol


class Timer(Protocol):
    def schedule(self, delay_ms: int, callback: Callable[[], None]) -> object:
        """Run `callback` after `delay_ms`; return an opaque cancellable handle."""
        ...

    def cancel(self, handle: object) -> None:
        """Cancel a scheduled callback; cancelling a fired handle is a no-op."""
        ...


__all__ = ["Timer"]
