"""Per-session stream state, its snapshot and the boundary reply helpers.

``InMemoryStreamStore`` owns the maps; this module holds the mutable
``ConnectionState`` (one frame ring + counters), renders its immutable
``StreamConnection`` view and owns the small id/bound/not-found replies so the
store stays inside the file-size law. Sequence allocation stays in the store.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.stream import FrameRing, StreamConnection, bounded_text


@dataclass(slots=True)
class ConnectionState:
    connection: StreamConnection
    ring: FrameRing
    sent: int = 0
    received: int = 0
    events: int = 0
    capped: int = 0
    last_event_id: str | None = None


@dataclass(slots=True)
class SessionStreams:
    connections: dict[str, ConnectionState] = field(default_factory=dict)
    next_seq: int = 1


def snapshot(connection: ConnectionState) -> StreamConnection:
    """Render the immutable view; counters and drop causes come from the ring."""
    base = connection.connection
    ring = connection.ring
    return StreamConnection(
        connection_id=base.connection_id,
        session_id=base.session_id,
        seq=base.seq,
        kind=base.kind,
        tab_id=base.tab_id,
        url=base.url,
        status=base.status,
        opened_ms=base.opened_ms,
        closed=base.closed,
        close_code=base.close_code,
        close_reason=base.close_reason,
        sent=connection.sent,
        received=connection.received,
        events=connection.events,
        dropped=ring.dropped,
        dropped_by_count=ring.dropped_by_count,
        dropped_by_bytes=ring.dropped_by_bytes,
        stored_frames=len(ring),
        stored_bytes=ring.stored_bytes,
        oldest_seq=ring.oldest_seq,
        last_seq=ring.last_seq,
        last_event_id=connection.last_event_id,
        capture=base.capture,
        capture_reason=base.capture_reason,
        capped=connection.capped,
    )


def session_key(session_id: object, maximum: int) -> str:
    return str(bounded_text("session_id", session_id, maximum))


def optional_text(param: str, value: object, maximum: int) -> str:
    """An absent value is stored as an empty string, not as NULL."""
    if value is None or value == "":
        return ""
    text = bounded_text(param, value, maximum)
    return "" if text is None else text


def not_found(connection_id: str) -> PageHandError:
    return PageHandError(
        ErrorCode.NETWORK_STREAM_NOT_FOUND,
        "stream connection not found in this session",
        details={"connection_id": connection_id},
        retryable=False,
    )


__all__ = [
    "ConnectionState",
    "SessionStreams",
    "not_found",
    "optional_text",
    "session_key",
    "snapshot",
]
