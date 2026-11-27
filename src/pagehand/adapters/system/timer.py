"""Asyncio timer adapter — production scheduling behind the Timer port."""

from __future__ import annotations

import asyncio
from collections.abc import Callable


class AsyncioTimer:
    def schedule(self, delay_ms: int, callback: Callable[[], None]) -> object:
        loop = asyncio.get_running_loop()
        return loop.call_later(max(0.0, delay_ms / 1_000), callback)

    def cancel(self, handle: object) -> None:
        if isinstance(handle, asyncio.TimerHandle):
            handle.cancel()


__all__ = ["AsyncioTimer"]
