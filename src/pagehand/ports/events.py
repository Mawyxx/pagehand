"""Event ports — one contract for push delivery and pull reads.

Why: the sink that receives a notification and the reader that pulls must be
able to reason about the same `PageEvent` sequence (A35/A39).
"""

from __future__ import annotations

from typing import Protocol

from pagehand.domain.events import PageEvent


class EventSink(Protocol):
    """Push side: receives the exact event that also lands in the ring."""

    def push(self, event: PageEvent) -> None: ...


class EventSource(Protocol):
    """Pull side: reads a bounded slice of the same ring."""

    def pull(
        self,
        session_id: str,
        cursor: int | None,
        limit: int,
    ) -> tuple[PageEvent, ...]: ...
