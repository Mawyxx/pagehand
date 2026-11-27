"""Bounded action trace — metadata only, never page values."""

from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
from typing import Any

from pagehand.domain.redact import redact_url


@dataclass(frozen=True, slots=True)
class TraceEntry:
    seq: int
    tool: str
    action: str
    element_id: str | None
    url_before: str
    url_after: str
    status: str
    navigation_id: str | None
    snapshot_id: str | None
    duration_ms: int
    result: str


class TraceJournal:
    """Why: the agent needs a cheap, bounded action history without page values."""

    def __init__(self, capacity: int = 2_000) -> None:
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self._entries: deque[TraceEntry] = deque(maxlen=capacity)
        self._seq = 0

    @property
    def seq(self) -> int:
        return self._seq

    def append(self, entry: TraceEntry) -> TraceEntry:
        self._seq += 1
        stored = TraceEntry(
            seq=self._seq,
            tool=entry.tool,
            action=entry.action,
            element_id=entry.element_id,
            url_before=redact_url(entry.url_before),
            url_after=redact_url(entry.url_after),
            status=entry.status,
            navigation_id=entry.navigation_id,
            snapshot_id=entry.snapshot_id,
            duration_ms=entry.duration_ms,
            result=entry.result,
        )
        self._entries.append(stored)
        return stored

    def tail(self, limit: int = 100) -> list[dict[str, Any]]:
        items = list(self._entries)[-limit:]
        return [asdict(item) for item in items]
