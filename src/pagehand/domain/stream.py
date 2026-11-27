"""WebSocket/SSE stream primitives — frame ring, close transition, capture state.

One owner for ``page_ws`` stream semantics (ARCH-M4 §5/§13): ``FrameRing`` owns
the sequence, count+byte eviction and explicit ``dropped`` accounting (A42/A56);
``close_state`` owns the terminal open→closed transition (B06); the capture
helpers own the ADR 0068 SSE promotion rules. Bounds, DTOs and payload paging live
in ``domain.stream_bounds``/``domain.stream_types`` and are re-exported here. No
I/O, no clock, no masking: payloads are stored complete up to the cap.
"""

from __future__ import annotations

from collections import deque
from dataclasses import replace

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.stream_bounds import (
    DIRECTIONS,
    KINDS,
    OPCODES,
    WIRES,
    PayloadPage,
    StreamBounds,
    bounded_int,
    bounded_text,
    page_payload,
    require_connection_id,
    require_kind,
    require_wire,
    stream_error,
    stream_limit,
)
from pagehand.domain.stream_types import (
    FramePage,
    StreamConnection,
    StreamFrame,
)

CAPTURE_AVAILABLE = "available"
CAPTURE_UNAVAILABLE = "unavailable"
# ADR 0068: the CDP ``Network.eventSourceMessageReceived`` producer is the only SSE
# event source. Every unavailable state names exactly why nothing was captured.
SSE_CAPTURE_REASON = "no_event_source_producer"
SSE_CAPTURE_PENDING = "awaiting_correlation"
SSE_CAPTURE_NO_EVENT = "no_event_observed"
SSE_CAPTURE_AMBIGUOUS = "correlation_ambiguous"
SSE_CAPTURE_DETACHED = "capture_detached"
SSE_CAPTURE_FAILED = "cdp_unavailable"
WS_OPEN_STATUS = 101
SSE_OPEN_STATUS = 200


def close_state(
    connection: StreamConnection,
    *,
    code: int | None = None,
    reason: str | None = None,
    bounds: StreamBounds | None = None,
) -> StreamConnection:
    """Terminal open→closed; a repeat is a no-op so close stays idempotent."""
    if connection.closed:
        return connection
    limits = bounds or StreamBounds()
    return replace(
        connection,
        closed=True,
        close_code=limits.check_close_code(code),
        close_reason=limits.check_reason(reason),
    )


def require_capture(value: object) -> str:
    """Only two capture states exist; anything else is a schema error."""
    if value not in (CAPTURE_AVAILABLE, CAPTURE_UNAVAILABLE):
        raise stream_error("capture must be available|unavailable", param="capture")
    return str(value)


def promote_capture_state(
    connection: StreamConnection,
    *,
    capture: object,
    reason: str | None = None,
    bounds: StreamBounds | None = None,
) -> StreamConnection:
    """ADR 0068: SSE capture is promoted only by evidence.

    ``available`` drops the reason; ``unavailable`` must name one. A non-SSE
    connection has no promotable state and a closed connection is terminal.
    """
    limits = bounds or StreamBounds()
    resolved = require_capture(capture)
    if connection.kind != "sse":
        raise stream_error("only an sse connection has a promotable capture", param="kind")
    if connection.closed:
        raise PageHandError(
            ErrorCode.NETWORK_STREAM_CLOSED,
            "stream is closed; the capture state was not changed",
            details={"connection_id": connection.connection_id},
            retryable=False,
        )
    if resolved == CAPTURE_AVAILABLE:
        return replace(connection, capture=resolved, capture_reason=None)
    reason_text = bounded_text("capture_reason", reason, limits.event_max, optional=True)
    if reason_text is None:
        raise stream_error("an unavailable capture state must name its reason", param="reason")
    return replace(connection, capture=resolved, capture_reason=reason_text)


class FrameRing:
    """Bounded per-connection queue: count + bytes, ordered seq, explicit drops."""

    def __init__(
        self,
        *,
        capacity: int = 1_000,
        byte_capacity: int = 16_777_216,
        payload_cap: int = 524_288,
        uid_max: int = 512,
        page_max: int = 1_000,
    ) -> None:
        self._capacity = bounded_int("frames", capacity, 1, 5_000_000)
        self._byte_capacity = bounded_int("connection_bytes", byte_capacity, 1, 1 << 62)
        self._payload_cap = bounded_int("payload_cap", payload_cap, 1, 1 << 62)
        self._uid_max = bounded_int("uid_max", uid_max, 1, 1 << 62)
        self._page_max = bounded_int("page_max", page_max, 1, 1 << 62)
        self._frames: deque[StreamFrame] = deque()
        self._bytes = 0
        self._next_seq = 1
        self._dropped_count = 0
        self._dropped_bytes = 0
        self._seen: dict[str, StreamFrame] = {}
        self._uid_order: deque[str] = deque()

    def append(
        self,
        *,
        connection_id: str,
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
        """Allocate one seq and store one frame; a repeated uid is stored once."""
        self._check_frame(direction, opcode, at_ms, payload)
        require_wire(wire)
        declared = len(payload or b"") if size is None else bounded_int("size", size, 0, 1 << 62)
        key = bounded_text("uid", uid, self._uid_max, optional=True)
        if key is not None and key in self._seen:
            return self._seen[key]
        stored, cut = self._stored_payload(payload)
        frame = StreamFrame(
            seq=self._next_seq,
            connection_id=connection_id,
            direction=direction,
            opcode=opcode,
            bytes=declared,
            at_ms=at_ms,
            payload=stored,
            event=event,
            event_id=event_id,
            payload_truncated=cut,
            wire=wire,
            payload_cap_exceeded=payload_cap_exceeded,
            uid=key,
        )
        self._next_seq += 1
        self._frames.append(frame)
        self._bytes += self._frame_bytes(frame)
        self._evict()
        if key is not None:
            self._remember(key, frame)
        return frame

    def page(self, since_seq: int = 0, limit: int | None = None) -> tuple[StreamFrame, ...]:
        """Frames with ``seq > since_seq``, oldest first, at most ``limit``."""
        after = bounded_int("since_seq", since_seq, 0, 1 << 62)
        resolved = bounded_int("limit", 200 if limit is None else limit, 1, self._page_max)
        return tuple(frame for frame in self._frames if frame.seq > after)[:resolved]

    @property
    def oldest_seq(self) -> int:
        return self._frames[0].seq if self._frames else 0

    @property
    def last_seq(self) -> int:
        return self._next_seq - 1

    @property
    def stored_bytes(self) -> int:
        return self._bytes

    @property
    def dropped(self) -> int:
        return self._dropped_count + self._dropped_bytes

    @property
    def dropped_by_count(self) -> int:
        return self._dropped_count

    @property
    def dropped_by_bytes(self) -> int:
        return self._dropped_bytes

    def __len__(self) -> int:
        return len(self._frames)

    def _check_frame(
        self,
        direction: str,
        opcode: str,
        at_ms: int,
        payload: bytes | None,
    ) -> None:
        if direction not in DIRECTIONS:
            raise stream_error(
                "frame direction is not allowlisted", param="direction", allowed=list(DIRECTIONS)
            )
        if opcode not in OPCODES:
            raise stream_error(
                "frame opcode is not allowlisted", param="opcode", allowed=list(OPCODES)
            )
        bounded_int("at_ms", at_ms, 0, 1 << 62)
        if payload is not None and not isinstance(payload, bytes):
            raise stream_error("payload must be bytes", param="payload")

    def _stored_payload(self, payload: bytes | None) -> tuple[bytes | None, bool]:
        if payload is None:
            return None, False
        if len(payload) <= self._payload_cap:
            return payload, False
        return payload[: self._payload_cap], True

    def _frame_bytes(self, frame: StreamFrame) -> int:
        return max(frame.payload_bytes, frame.bytes if frame.payload is None else 0)

    def _evict(self) -> None:
        while len(self._frames) > self._capacity:
            self._drop_left(by_bytes=False)
        while self._bytes > self._byte_capacity and len(self._frames) > 1:
            self._drop_left(by_bytes=True)

    def _drop_left(self, *, by_bytes: bool) -> None:
        removed = self._frames.popleft()
        self._bytes -= self._frame_bytes(removed)
        if by_bytes:
            self._dropped_bytes += 1
        else:
            self._dropped_count += 1

    def _remember(self, key: str, frame: StreamFrame) -> None:
        self._seen[key] = frame
        self._uid_order.append(key)
        while len(self._uid_order) > self._capacity:
            self._seen.pop(self._uid_order.popleft(), None)


__all__ = [
    "CAPTURE_AVAILABLE",
    "CAPTURE_UNAVAILABLE",
    "DIRECTIONS",
    "FramePage",
    "FrameRing",
    "KINDS",
    "OPCODES",
    "PayloadPage",
    "SSE_CAPTURE_AMBIGUOUS",
    "SSE_CAPTURE_DETACHED",
    "SSE_CAPTURE_FAILED",
    "SSE_CAPTURE_NO_EVENT",
    "SSE_CAPTURE_PENDING",
    "SSE_CAPTURE_REASON",
    "SSE_OPEN_STATUS",
    "StreamBounds",
    "StreamConnection",
    "StreamFrame",
    "WIRES",
    "WS_OPEN_STATUS",
    "bounded_int",
    "bounded_text",
    "close_state",
    "page_payload",
    "promote_capture_state",
    "require_capture",
    "require_connection_id",
    "require_kind",
    "require_wire",
    "stream_error",
    "stream_limit",
]
