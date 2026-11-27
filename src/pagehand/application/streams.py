"""Stream service — the thin application owner for ``page_ws``.

Boundary order: session resolve → connection resolve in that session → bounds →
transmit on the wire → store mutation → metadata-only audit (foreign ids are
``NETWORK_STREAM_NOT_FOUND``). Send/close ask the session's ``StreamTransmitter``
first and record only what the wire accepted (ADR 0067):
a rejected transmit raises a named error and appends no frame, while a channel
without a routed socket raises ``NETWORK_TRANSMIT_UNAVAILABLE`` instead of
claiming a local write. Payload paging is pure math from ``domain.stream_bounds``
and never keeps a second frame buffer; send/close audit carries ids, sizes and
codes only (A19/ADR 0060). Frames report the SSE capture state and ``has_more``.
"""

from __future__ import annotations

import asyncio

from pagehand.application.audit import AuditLog
from pagehand.application.session import SessionRegistry
from pagehand.application.stream_audit import StreamAudit
from pagehand.application.stream_transmit import (
    TransmitterRegistry,
    close_socket,
    refused_transmit_error,
    transmit_frame,
)
from pagehand.application.stream_views import (
    DELIVERY_SOCKET_ALREADY_CLOSED,
    DELIVERY_SOCKET_CLOSED,
    DELIVERY_TRANSMITTED,
    delivery_fields,
    event_index,
    frame_row,
)
from pagehand.application.stream_write import outbound_payload, require_writable
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.stream import (
    StreamBounds,
    StreamConnection,
    require_connection_id,
    require_kind,
)
from pagehand.domain.stream_bounds import bounded_int
from pagehand.ports.clock import Clock
from pagehand.ports.streams import StreamCounter, StreamStore, StreamTransmitter


class StreamService:
    def __init__(
        self,
        store: StreamStore,
        sessions: SessionRegistry,
        clock: Clock,
        *,
        audit: AuditLog | None = None,
        bounds: StreamBounds | None = None,
        links: StreamCounter | None = None,
        transmitters: TransmitterRegistry | None = None,
    ) -> None:
        self._store = store
        self._sessions = sessions
        self._clock = clock
        self._audit = StreamAudit(audit)
        self._bounds = bounds or StreamBounds()
        # T-866: a local write still republishes the one ring count on the ws
        # record; the link stores ids only and never a frame byte.
        self._links = links
        # ADR 0067: the outbound edge is resolved per session; without one the
        # write fails closed (NETWORK_TRANSMIT_UNAVAILABLE), never local-only.
        self._transmitters = transmitters
        # One writer per connection: two parallel sends cannot share a seq.
        self._write_lock = asyncio.Lock()

    # -- reads -------------------------------------------------------------

    def connections(
        self,
        session_id: str,
        *,
        kind: str | None = None,
        since_seq: int | None = None,
    ) -> dict[str, object]:
        session = self._sessions.get(session_id)
        wanted = None if kind is None else require_kind(kind)
        rows = self._store.list(session.session_id, kind=wanted, since_seq=since_seq)
        return {
            "session_id": session.session_id,
            "kind": wanted,
            "count": len(rows),
            "connections": [row.to_dict() for row in rows],
        }

    def frames(
        self,
        session_id: str,
        connection_id: str,
        *,
        since_seq: int = 0,
        limit: int | None = None,
        include_payload: bool = True,
        payload_limit: int | None = None,
        payload_offset: int = 0,
    ) -> dict[str, object]:
        session = self._sessions.get(session_id)
        target = require_connection_id(connection_id)
        connection = self._store.get(session.session_id, target)
        page = self._store.frames(
            session.session_id,
            target,
            since_seq=bounded_int("since_seq", since_seq, 0, 1 << 62),
            limit=limit,
        )
        rows = [
            frame_row(
                frame,
                include_payload=include_payload,
                payload_limit=payload_limit,
                payload_offset=payload_offset,
                bounds=self._bounds,
            )
            for frame in page.frames
        ]
        return {
            "session_id": session.session_id,
            "connection_id": target,
            "kind": connection.kind,
            "status": connection.status,
            "closed": connection.closed,
            "reason": connection.close_reason,
            "capture": connection.capture,
            "capture_reason": connection.capture_reason,
            "frames": rows,
            "events": event_index(rows) if connection.kind == "sse" else [],
            "count": len(rows),
            "dropped": page.dropped,
            "dropped_by_count": page.dropped_by_count,
            "dropped_by_bytes": page.dropped_by_bytes,
            "oldest_seq": page.oldest_seq,
            "last_seq": page.last_seq,
            "truncated": page.truncated,
            "has_more": page.has_more,
            "next_since_seq": rows[-1]["seq"] if rows else page.last_seq,
        }

    # -- writes ------------------------------------------------------------

    async def send(
        self,
        session_id: str,
        connection_id: str,
        *,
        text: str | None = None,
        base64_value: str | None = None,
        opcode: str | None = None,
    ) -> dict[str, object]:
        """Forward exactly one frame, then record it; nothing on failure (ADR 0067).

        Validation and the size/opcode bounds run before the lock; the wire
        attempt runs inside it so two parallel sends keep the store order. Nothing
        is stored unless the frame was accepted; ``accepted=False`` raises first.
        """
        session = self._sessions.get(session_id)
        target = require_connection_id(connection_id)
        payload, resolved_opcode = outbound_payload(text, base64_value, opcode, self._bounds)
        async with self._write_lock:
            connection = self._store.get(session.session_id, target)
            require_writable(connection)
            transmitter = self._transmitter(session.session_id)
            sent = await transmit_frame(
                transmitter, session.session_id, target, payload, resolved_opcode
            )
            if not sent.accepted:
                raise refused_transmit_error(sent, session.session_id, target)
            frame = self._store.append(
                session.session_id,
                target,
                direction="sent",
                opcode=sent.opcode,
                size=sent.bytes,
                at_ms=self._clock.now_ms(),
                payload=payload,
            )
            if self._links is not None:
                self._links.sync(session.session_id, target)
            self._audit.write(
                session.session_id,
                "send",
                target,
                mode=sent.opcode,
                count=sent.bytes,
            )
        return {
            "session_id": session.session_id,
            "connection_id": target,
            "frame_seq": frame.seq,
            "opcode": sent.opcode,
            "bytes": sent.bytes,
            "at_ms": frame.at_ms,
            **delivery_fields(
                transmitted=True,
                socket_closed=False,
                delivery=DELIVERY_TRANSMITTED,
                transport=sent.transport,
            ),
        }

    async def close(
        self,
        session_id: str,
        connection_id: str,
        *,
        code: int | None = 1_000,
        reason: str = "",
    ) -> dict[str, object]:
        """Close the socket, then the tombstone; a repeat is ``already_closed``.

        The close is forwarded before the store transition. A wire that is
        already gone still closes the tombstone exactly once (``socket_closed``
        stays false, ``delivery`` says ``socket_already_closed``); a repeated
        close returns ``already_closed`` with no second audit row.
        """
        session = self._sessions.get(session_id)
        target = require_connection_id(connection_id)
        resolved_code = self._bounds.check_close_code(code)
        resolved_reason = self._bounds.check_reason(reason)
        async with self._write_lock:
            connection = self._store.get(session.session_id, target)
            if connection.closed:
                return self._closed_result(
                    session.session_id, target, connection, already_closed=True
                )
            transmitter = self._transmitter(session.session_id)
            closed = await close_socket(
                transmitter, session.session_id, target, resolved_code, resolved_reason
            )
            stored, already_closed = self._store.close(
                session.session_id,
                target,
                code=closed.code,
                reason=closed.reason or resolved_reason,
            )
            if not already_closed:
                self._audit.write(
                    session.session_id,
                    "close",
                    target,
                    code=stored.close_code,
                    reason_chars=len(stored.close_reason or ""),
                )
        return self._closed_result(
            session.session_id,
            target,
            stored,
            already_closed=already_closed,
            socket_closed=closed.accepted,
            transport=closed.transport,
        )

    # -- internals ---------------------------------------------------------

    def _transmitter(self, session_id: str) -> StreamTransmitter:
        """Fail closed when no outbound edge is bound to this session."""
        if self._transmitters is None:
            raise PageHandError(
                ErrorCode.NETWORK_TRANSMIT_UNAVAILABLE,
                "no outbound WebSocket owner is bound to this session",
                details={"session_id": session_id, "reason": "no_transmitter"},
                retryable=False,
            )
        return self._transmitters.require(session_id)

    def _closed_result(
        self,
        session_id: str,
        connection_id: str,
        connection: StreamConnection,
        *,
        already_closed: bool,
        socket_closed: bool = False,
        transport: str = "",
    ) -> dict[str, object]:
        return {
            "session_id": session_id,
            "connection_id": connection_id,
            "closed": True,
            "already_closed": already_closed,
            "code": connection.close_code,
            "reason": connection.close_reason,
            **delivery_fields(
                transmitted=False,
                socket_closed=socket_closed,
                delivery=(
                    DELIVERY_SOCKET_CLOSED if socket_closed else DELIVERY_SOCKET_ALREADY_CLOSED
                ),
                transport=transport,
            ),
        }


__all__ = ["StreamService"]
