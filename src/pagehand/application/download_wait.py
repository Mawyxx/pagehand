"""Download waiters — futures resolved by terminal callbacks, never by polling.

Why: ``page_wait_for(condition="download")`` must resolve on the first real
terminal record without a sleeper or a loop (T-1048). The registry is the only
owner of pending waiters: the sink callbacks settle them synchronously, a timeout
is ``asyncio.wait_for`` over the caller's budget, and ``release`` settles every
remaining waiter as unmatched so a closing session cannot hang a wait (T-1049,
ARCH-DOWNLOADS §7).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from pagehand.domain.download import DownloadRecord
from pagehand.domain.download_state import DownloadState


@dataclass(slots=True)
class DownloadWaiter:
    """One pending wait: the filters, the future and the honest ``seen`` count."""

    future: asyncio.Future[DownloadRecord | None]
    download_id: str | None
    states: frozenset[DownloadState]
    since_seq: int
    seen: int = 0

    def accepts(self, record: DownloadRecord) -> bool:
        if record.seq <= self.since_seq:
            return False
        if self.download_id is not None and record.download_id != self.download_id:
            return False
        return record.state in self.states


@dataclass(slots=True)
class DownloadWaiters:
    """Per-session pending waits; settlement is synchronous and idempotent."""

    _items: list[DownloadWaiter] = field(default_factory=list)

    def add(
        self,
        *,
        download_id: str | None,
        states: frozenset[DownloadState],
        since_seq: int,
    ) -> DownloadWaiter:
        waiter = DownloadWaiter(
            future=asyncio.get_running_loop().create_future(),
            download_id=download_id,
            states=states,
            since_seq=since_seq,
        )
        self._items.append(waiter)
        return waiter

    def drop(self, waiter: DownloadWaiter) -> None:
        """Remove a timed-out waiter; its future was cancelled by ``wait_for``."""
        if waiter in self._items:
            self._items.remove(waiter)

    def settle(self, record: DownloadRecord) -> None:
        """Resolve every waiter this terminal record satisfies; count the misses."""
        for waiter in list(self._items):
            if waiter.future.done():
                self._items.remove(waiter)
                continue
            if waiter.accepts(record):
                self._items.remove(waiter)
                waiter.future.set_result(record)
            elif record.seq > waiter.since_seq:
                waiter.seen += 1

    def close(self) -> None:
        """Session close: ``None`` means "no terminal record", never a fake match."""
        pending, self._items = self._items, []
        for waiter in pending:
            if not waiter.future.done():
                waiter.future.set_result(None)


__all__ = ["DownloadWaiter", "DownloadWaiters"]
