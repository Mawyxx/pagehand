"""System clock and sleeper adapters."""

from __future__ import annotations

import asyncio
import time


class SystemClock:
    def now_ms(self) -> int:
        return time.time_ns() // 1_000_000

    def monotonic_ms(self) -> int:
        return time.monotonic_ns() // 1_000_000


class SystemSleeper:
    async def sleep_ms(self, ms: int) -> None:
        if ms < 0:
            raise ValueError("ms must be non-negative")
        await asyncio.sleep(ms / 1000)
