"""System ID generator — opaque, prefixed, monotonic."""

from __future__ import annotations


class SystemIdGenerator:
    def __init__(self) -> None:
        self._counters: dict[str, int] = {}

    def _next(self, prefix: str) -> str:
        value = self._counters.get(prefix, 0) + 1
        self._counters[prefix] = value
        return f"{prefix}_{value}"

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
        # `dl` never collides with the dispatch `d_` prefix.
        return self._next("dl")
