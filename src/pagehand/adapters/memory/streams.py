"""In-memory stream store — the production frame ring for the M4 slice.

Per-session maps hold the only frame storage (``page_ws`` and the ws record read
this one store, ARCH-M4 §5). Each connection owns a bounded ``FrameRing``; a new
frame and a session ``release`` are the only writers, so parallel sends serialize
in ``StreamService``. Closed connections stay as tombstones until the per-session
entry bound evicts the oldest closed one; a live connection is never trimmed.
"""

from __future__ import annotations

from pagehand.adapters.memory.stream_state import (
    ConnectionState,
    SessionStreams,
    not_found,
    optional_text,
    session_key,
    snapshot,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.stream import (
    CAPTURE_AVAILABLE,
    SSE_OPEN_STATUS,
    WS_OPEN_STATUS,
    FramePage,
    FrameRing,
    StreamBounds,
    StreamConnection,
    StreamFrame,
    bounded_int,
    bounded_text,
    close_state,
    promote_capture_state,
    require_capture,
    require_connection_id,
    require_kind,
)
from pagehand.domain.stream_bounds import stream_limit


class InMemoryStreamStore:
    """Bounded per-session stream registry; no unbounded map, no second buffer."""

    def __init__(
        self,
        *,
        bounds: StreamBounds | None = None,
        frame_limit: int | None = None,
        byte_limit: int | None = None,
    ) -> None:
        self._bounds = bounds or StreamBounds()
        self._frame_limit = self._bounds.check_frames(frame_limit)
        self._byte_limit = self._bounds.check_connection_bytes(byte_limit)
        self._sessions: dict[str, SessionStreams] = {}

    # -- lifecycle ---------------------------------------------------------

    def open(
        self,
        session_id: str,
        connection_id: str,
        *,
        tab_id: str,
        kind: str,
        url: str,
        opened_ms: int,
        capture: str = CAPTURE_AVAILABLE,
        capture_reason: str | None = None,
    ) -> StreamConnection:
        """Register a connection; reopening an open id is idempotent."""
        key = session_key(session_id, self._bounds.id_max)
        target = require_connection_id(connection_id, self._bounds.id_max)
        stream_kind = require_kind(kind)
        session = self._sessions.setdefault(key, SessionStreams())
        existing = session.connections.get(target)
        if existing is not None and not existing.connection.closed:
            return snapshot(existing)
        if self._live_count(session) >= self._bounds.connections:
            raise stream_limit("connections", self._live_count(session), self._bounds.connections)
        base = StreamConnection(
            connection_id=target,
            session_id=key,
            seq=session.next_seq,
            kind=stream_kind,
            tab_id=optional_text("tab_id", tab_id, self._bounds.tab_max),
            url=optional_text("url", url, self._bounds.url_max),
            status=WS_OPEN_STATUS if stream_kind == "ws" else SSE_OPEN_STATUS,
            opened_ms=bounded_int("opened_ms", opened_ms, 0, 1 << 62),
            capture=require_capture(capture),
            capture_reason=bounded_text(
                "capture_reason", capture_reason, self._bounds.event_max, optional=True
            ),
        )
        session.next_seq += 1
        session.connections[target] = ConnectionState(
            connection=base,
            ring=FrameRing(
                capacity=self._frame_limit,
                byte_capacity=self._byte_limit,
                payload_cap=self._bounds.payload_cap,
                uid_max=self._bounds.uid_max,
                page_max=self._bounds.page_max,
            ),
        )
        self._trim(session)
        return snapshot(session.connections[target])

    def close(
        self,
        session_id: str,
        connection_id: str,
        *,
        code: int | None = None,
        reason: str | None = None,
    ) -> tuple[StreamConnection, bool]:
        """Terminal close; a second close reports ``already_closed`` with no error."""
        target = require_connection_id(connection_id, self._bounds.id_max)
        session = self._existing(session_id)
        connection = None if session is None else session.connections.get(target)
        if session is None or connection is None:
            raise not_found(target)
        if connection.connection.closed:
            return snapshot(connection), True
        connection.connection = close_state(
            connection.connection, code=code, reason=reason, bounds=self._bounds
        )
        self._trim(session)
        return snapshot(connection), False

    def release(self, session_id: str) -> None:
        """Drop every connection, tombstone and frame for a closed session."""
        self._sessions.pop(str(session_id), None)

    def promote_capture(
        self,
        session_id: str,
        connection_id: str,
        capture: str,
        reason: str | None = None,
    ) -> StreamConnection:
        """ADR 0068: a thin transition over the domain capture-state owner."""
        target = require_connection_id(connection_id, self._bounds.id_max)
        session = self._existing(session_id)
        connection = None if session is None else session.connections.get(target)
        if session is None or connection is None:
            raise not_found(target)
        connection.connection = promote_capture_state(
            connection.connection, capture=capture, reason=reason, bounds=self._bounds
        )
        return snapshot(connection)

    # -- reads -------------------------------------------------------------

    def lookup(self, session_id: str, connection_id: str) -> StreamConnection | None:
        """Non-raising resolve for the callback boundary; ``None`` means absent."""
        target = require_connection_id(connection_id, self._bounds.id_max)
        session = self._existing(session_id)
        connection = None if session is None else session.connections.get(target)
        return None if connection is None else snapshot(connection)

    def get(self, session_id: str, connection_id: str) -> StreamConnection:
        target = require_connection_id(connection_id, self._bounds.id_max)
        connection = self.lookup(session_id, target)
        if connection is None:
            raise not_found(target)
        return connection

    def list(
        self,
        session_id: str,
        *,
        kind: str | None = None,
        since_seq: int | None = None,
    ) -> tuple[StreamConnection, ...]:
        wanted = None if kind is None else require_kind(kind)
        after = None if since_seq is None else bounded_int("since_seq", since_seq, 0, 1 << 62)
        session = self._existing(session_id)
        if session is None:
            return ()
        rows = [
            snapshot(connection)
            for connection in session.connections.values()
            if (wanted is None or connection.connection.kind == wanted)
            and (after is None or connection.connection.seq > after)
        ]
        return tuple(rows)

    def frames(
        self,
        session_id: str,
        connection_id: str,
        *,
        since_seq: int = 0,
        limit: int | None = None,
    ) -> FramePage:
        target = require_connection_id(connection_id, self._bounds.id_max)
        session = self._existing(session_id)
        connection = None if session is None else session.connections.get(target)
        if connection is None:
            raise not_found(target)
        after = bounded_int("since_seq", since_seq, 0, 1 << 62)
        page_limit = self._bounds.check_page(limit)
        ring = connection.ring
        # ADR 0068: a capture state that later became unavailable never hides
        # frames that were already captured; an uncaptured stream has none.
        rows = ring.page(after, page_limit)
        oldest = ring.oldest_seq
        last_returned = rows[-1].seq if rows else after
        return FramePage(
            frames=rows,
            dropped=ring.dropped,
            dropped_by_count=ring.dropped_by_count,
            dropped_by_bytes=ring.dropped_by_bytes,
            oldest_seq=oldest,
            last_seq=ring.last_seq,
            truncated=bool(oldest) and after < oldest - 1,
            total=len(ring),
            has_more=ring.last_seq > last_returned,
        )

    # -- writes ------------------------------------------------------------

    def append(
        self,
        session_id: str,
        connection_id: str,
        *,
        direction: str,
        opcode: str,
        size: int | None,
        at_ms: int,
        payload: bytes | None = None,
        event: str | None = None,
        event_id: str | None = None,
        uid: str | None = None,
        wire: str = "ws",
        payload_cap_exceeded: bool = False,
    ) -> StreamFrame:
        target = require_connection_id(connection_id, self._bounds.id_max)
        session = self._existing(session_id)
        connection = None if session is None else session.connections.get(target)
        if connection is None:
            raise not_found(target)
        if connection.connection.closed:
            raise PageHandError(
                ErrorCode.NETWORK_STREAM_CLOSED,
                "stream is closed; the frame was not accepted",
                details={
                    "connection_id": target,
                    "reason": connection.connection.close_reason,
                },
                retryable=False,
            )
        before = connection.ring.last_seq
        frame = connection.ring.append(
            connection_id=target,
            direction=direction,
            opcode=opcode,
            size=size,
            at_ms=at_ms,
            payload=payload,
            event=bounded_text("event", event, self._bounds.event_max, optional=True),
            event_id=bounded_text("event_id", event_id, self._bounds.event_id_max, optional=True),
            uid=uid,
            wire=wire,
            payload_cap_exceeded=payload_cap_exceeded,
        )
        if connection.ring.last_seq == before:
            # A repeated frame_uid is one stored frame; no seq, no counter.
            return frame
        if direction == "sent":
            connection.sent += 1
        else:
            connection.received += 1
        if payload_cap_exceeded:
            connection.capped += 1
        if connection.connection.kind == "sse":
            connection.events += 1
            if frame.event_id is not None:
                connection.last_event_id = frame.event_id
        return frame

    # -- internals ---------------------------------------------------------

    def _existing(self, session_id: str) -> SessionStreams | None:
        return self._sessions.get(session_key(session_id, self._bounds.id_max))

    def _live_count(self, session: SessionStreams) -> int:
        return sum(1 for item in session.connections.values() if not item.connection.closed)

    def _trim(self, session: SessionStreams) -> None:
        limit = self._bounds.connections
        if len(session.connections) <= limit:
            return
        closed = [key for key, item in session.connections.items() if item.connection.closed]
        for key in closed[: len(session.connections) - limit]:
            session.connections.pop(key, None)


__all__ = ["InMemoryStreamStore"]
