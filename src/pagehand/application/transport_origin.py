"""Per-origin concurrency and pacing for automated navigation (TRANSPORT §4).

One bounded map keyed by ``(session, origin label)``: a slot limits in-flight
navigations to ``per_origin_concurrency`` and the pacer waits ``min_delay_ms``
plus deterministic jitter since the previous dispatch. There is no global
limiter and no full URL in the key — only a hashed origin label.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from pagehand.domain.transport import origin_label, pace_delay
from pagehand.domain.transport_types import PolitenessPolicy
from pagehand.ports.clock import Clock, Sleeper


class _OriginState:
    """Concurrency limit + last-dispatch instant for one session origin."""

    __slots__ = ("last_started_ms", "limit", "lock")

    def __init__(self, *, limit: int) -> None:
        self.limit = max(1, limit)
        self.lock = asyncio.Semaphore(self.limit)
        self.last_started_ms: int | None = None


class OriginPacer:
    def __init__(
        self,
        clock: Clock,
        sleeper: Sleeper | None,
        *,
        cap: int,
    ) -> None:
        self._clock = clock
        self._sleeper = sleeper
        self._cap = max(1, cap)
        self._origins: OrderedDict[tuple[str, str], _OriginState] = OrderedDict()

    @asynccontextmanager
    async def slot(
        self, session_id: str, url: str, policy: PolitenessPolicy
    ) -> AsyncIterator[None]:
        label = origin_label(url)
        if not label:
            yield
            return
        state = self._state(session_id, label, policy)
        async with state.lock:
            await self._pace(state, policy, label)
            yield

    def _state(self, session_id: str, label: str, policy: PolitenessPolicy) -> _OriginState:
        key = (session_id, label)
        state = self._origins.get(key)
        if state is None or state.limit != policy.per_origin_concurrency:
            # A changed policy takes effect on the next navigation; an in-flight
            # dispatch keeps the semaphore it acquired.
            state = _OriginState(limit=policy.per_origin_concurrency)
            self._origins[key] = state
            self._trim()
        self._origins.move_to_end(key)
        return state

    async def _pace(self, state: _OriginState, policy: PolitenessPolicy, label: str) -> None:
        delay = pace_delay(policy, label)
        now = self._clock.monotonic_ms()
        if delay > 0 and self._sleeper is not None and state.last_started_ms is not None:
            remaining = delay - (now - state.last_started_ms)
            if remaining > 0:
                await self._sleeper.sleep_ms(remaining)
        state.last_started_ms = self._clock.monotonic_ms()

    def _trim(self) -> None:
        while len(self._origins) > self._cap:
            self._origins.popitem(last=False)


__all__ = ["OriginPacer"]
