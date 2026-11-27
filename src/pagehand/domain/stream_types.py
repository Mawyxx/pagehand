"""Stream read-model DTOs — connection, frame and frame page (no behaviour).

Kept beside ``domain.stream`` (A11); ``domain.stream`` re-exports them so callers
keep one import. ``StreamConnection.to_dict`` is the one agent-visible shape for
``page_ws(action=connections)``; payloads are never masked here (ADR 0060).
"""

from __future__ import annotations

from dataclasses import dataclass

_Bytes = bytes


@dataclass(frozen=True, slots=True)
class StreamConnection:
    """One WS/SSE connection snapshot; counters come from the same frame ring."""

    connection_id: str
    session_id: str
    seq: int
    kind: str
    tab_id: str
    url: str
    status: int
    opened_ms: int
    closed: bool = False
    close_code: int | None = None
    close_reason: str | None = None
    sent: int = 0
    received: int = 0
    events: int = 0
    dropped: int = 0
    dropped_by_count: int = 0
    dropped_by_bytes: int = 0
    stored_frames: int = 0
    stored_bytes: int = 0
    oldest_seq: int = 0
    last_seq: int = 0
    last_event_id: str | None = None
    capture: str = "available"
    capture_reason: str | None = None
    capped: int = 0

    def to_dict(self) -> dict[str, object]:
        return {
            "connection_id": self.connection_id,
            "session_id": self.session_id,
            "seq": self.seq,
            "kind": self.kind,
            "tab_id": self.tab_id,
            "url": self.url,
            "status": self.status,
            "opened_ms": self.opened_ms,
            "closed": self.closed,
            "state": "closed" if self.closed else "open",
            "close_code": self.close_code,
            "reason": self.close_reason,
            "frames": self.stored_frames,
            # One count per callback: an SSE event is a `received` frame as well as
            # an `events[]` entry, so adding both would double-count it (T-971).
            "total_frames": self.sent + self.received,
            "sent": self.sent,
            "received": self.received,
            "events": self.events,
            "dropped": self.dropped,
            "dropped_by_count": self.dropped_by_count,
            "dropped_by_bytes": self.dropped_by_bytes,
            "capped": self.capped,
            "stored_bytes": self.stored_bytes,
            "oldest_seq": self.oldest_seq,
            "last_seq": self.last_seq,
            "last_event_id": self.last_event_id,
            "capture": self.capture,
            "capture_reason": self.capture_reason,
        }


@dataclass(frozen=True, slots=True)
class StreamFrame:
    """One stored frame or SSE event; ``payload`` is complete up to the cap."""

    seq: int
    connection_id: str
    direction: str
    opcode: str
    bytes: int
    at_ms: int
    payload: _Bytes | None = None
    event: str | None = None
    event_id: str | None = None
    payload_truncated: bool = False
    wire: str = "ws"
    payload_cap_exceeded: bool = False
    uid: str | None = None

    @property
    def payload_bytes(self) -> int:
        return 0 if self.payload is None else len(self.payload)


@dataclass(frozen=True, slots=True)
class FramePage:
    """A frame page plus the one drop/eviction account (no silent gap)."""

    frames: tuple[StreamFrame, ...]
    dropped: int
    dropped_by_count: int
    dropped_by_bytes: int
    oldest_seq: int
    last_seq: int
    truncated: bool
    total: int
    has_more: bool = False


__all__ = ["FramePage", "StreamConnection", "StreamFrame"]
