"""Deterministic clock and IDs for tests."""

from __future__ import annotations

from collections import defaultdict
from itertools import count


class FakeClock:
    def __init__(self, start_ms: int = 1_000) -> None:
        self._now = start_ms
        self._mono = 0

    def now_ms(self) -> int:
        return self._now

    def monotonic_ms(self) -> int:
        return self._mono

    def advance(self, ms: int) -> None:
        self._now += ms
        self._mono += ms


class FakeSleeper:
    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock
        self.sleeps: list[int] = []

    async def sleep_ms(self, ms: int) -> None:
        self.sleeps.append(ms)
        self._clock.advance(ms)


class SeqIdGenerator:
    def __init__(self) -> None:
        self._counters: dict[str, count] = defaultdict(lambda: count(1))

    def _next(self, prefix: str) -> str:
        return f"{prefix}_{next(self._counters[prefix])}"

    def session(self) -> str:
        return self._next("s")

    def tab(self) -> str:
        return self._next("tab")

    def snapshot(self) -> str:
        return self._next("snap")

    def navigation(self) -> str:
        return self._next("nav")

    def request(self) -> str:
        return self._next("req")

    def watch(self) -> str:
        return self._next("w")

    def task(self) -> str:
        return self._next("task")

    def job(self) -> str:
        return self._next("job")

    def handoff(self) -> str:
        return self._next("h")

    def dispatch(self) -> str:
        return self._next("d")

    def profile(self) -> str:
        return self._next("p")

    def key(self) -> str:
        return self._next("k")

    def lease(self) -> str:
        return self._next("l")

    def secret(self) -> str:
        return self._next("sec")

    def bundle(self) -> str:
        return self._next("b")

    def recording(self) -> str:
        return self._next("rec")

    def download(self) -> str:
        return self._next("dl")
