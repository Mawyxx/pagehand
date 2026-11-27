"""Time ports — injected so domain/application stay deterministic."""

from __future__ import annotations

from typing import Protocol


class Clock(Protocol):
    def now_ms(self) -> int:
        """Wall-clock milliseconds since the Unix epoch."""
        ...

    def monotonic_ms(self) -> int:
        """Monotonic milliseconds for durations and deadlines."""
        ...


class Sleeper(Protocol):
    async def sleep_ms(self, ms: int) -> None:
        """Sleep in the injected clock domain; faked in tests."""
        ...
