"""Ingest boundary DTOs and small value helpers (kept out of the writer, A11).

The Playwright adapter maps browser callbacks into these frozen values; the
writer in ``network_ingest`` owns the epoch, the recorder, the events and the
stream store. Frame payloads are carried as bytes so the one stream store owns
the bounded capture (no payload is dropped silently, ADR 0060).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network_body import RecordBody
from pagehand.domain.stream_bounds import (
    DIRECTIONS,
    OPCODES,
    require_connection_id,
    require_kind,
    require_wire,
)

MAX_ERROR_CHARS = 512
_WEBSOCKET = "websocket"
SSE_MIME = "text/event-stream"


@dataclass(frozen=True, slots=True)
class IngestRequest:
    """Boundary DTO the Playwright adapter fills from a request callback."""

    request_id: str
    method: str
    url: str
    resource_type: str = "other"
    tab_id: str = ""
    navigation_id: str = ""
    headers: Sequence[tuple[str, str]] = ()
    body: RecordBody | bytes | None = None
    request_bytes: int | None = None
    initiator: Mapping[str, str] = field(default_factory=dict)
    from_navigation: bool = False


@dataclass(frozen=True, slots=True)
class IngestResponse:
    """Boundary DTO for a response callback; values stay in the record."""

    status: int
    mime_type: str = ""
    final_url: str = ""
    headers: Sequence[tuple[str, str]] = ()
    body: RecordBody | bytes | None = None
    # ``response_bytes`` is the wire/transfer size the protocol reported;
    # ``body_bytes`` is the decoded payload length. They are not the same number
    # for gzip/brotli/chunked responses (A3).
    response_bytes: int | None = None
    body_bytes: int | None = None
    timing: Mapping[str, int | None] = field(default_factory=dict)
    redirect_chain: Sequence[Mapping[str, object]] = ()


@dataclass(frozen=True, slots=True)
class IngestStream:
    connection_id: str
    tab_id: str = ""
    url: str = ""
    kind: str = "ws"
    opened_ms: int = 0
    capture: str = "available"
    capture_reason: str | None = None


@dataclass(frozen=True, slots=True)
class IngestFrame:
    connection_id: str
    size: int = 0
    direction: str = "received"
    opcode: str = "text"
    payload: bytes | None = None
    at_ms: int = 0
    event: str | None = None
    event_id: str | None = None
    uid: str | None = None
    # The producer that observed the frame; ADR 0068 adds the SSE event source.
    wire: str = "ws"
    # An event the producer observed but could not store inside the per-kind cap:
    # it is recorded once as an id-bearing metadata row, never sliced.
    payload_cap_exceeded: bool = False


def as_body(value: RecordBody | bytes | None) -> RecordBody:
    if isinstance(value, bytes):
        return RecordBody(data=value)
    if value is None:
        return RecordBody()
    return value


def kind_of(resource_type: str) -> str:
    return "ws" if resource_type == _WEBSOCKET else "http"


def is_sse_mime(value: object) -> bool:
    """``text/event-stream`` with optional parameters is the only SSE signal."""
    if not isinstance(value, str):
        return False
    return value.split(";", 1)[0].strip().lower() == SSE_MIME


def require_frame(frame: IngestFrame, limit: int) -> None:
    """One boundary owner for frame metadata; the acceptance cap is inclusive.

    A metadata-only row for an event the producer could not store inside the cap
    carries the observed size and no payload, so the size check would reject the
    honest record of the drop; ``payload_cap_exceeded`` marks that case (T-958).
    """
    require_wire(frame.wire)
    if frame.size < 0:
        raise PageHandError(
            ErrorCode.SCHEMA_INVALID,
            "frame size must be a non-negative integer",
            details={"param": "size", "value": frame.size},
        )
    if frame.size > limit and not frame.payload_cap_exceeded:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            "frame size exceeds the configured maximum",
            details={"param": "size", "max": limit},
        )
    if frame.payload is not None and len(frame.payload) > limit:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            "frame payload exceeds the configured maximum",
            details={"param": "payload", "max": limit},
        )
    if frame.direction not in DIRECTIONS:
        raise PageHandError(
            ErrorCode.SCHEMA_INVALID,
            "frame direction is not allowlisted",
            details={"param": "direction", "allowed": list(DIRECTIONS)},
        )
    if frame.opcode not in OPCODES:
        raise PageHandError(
            ErrorCode.SCHEMA_INVALID,
            "frame opcode is not allowlisted",
            details={"param": "opcode", "allowed": list(OPCODES)},
        )


__all__ = [
    "DIRECTIONS",
    "IngestFrame",
    "IngestRequest",
    "IngestResponse",
    "IngestStream",
    "MAX_ERROR_CHARS",
    "OPCODES",
    "SSE_MIME",
    "as_body",
    "is_sse_mime",
    "kind_of",
    "require_connection_id",
    "require_frame",
    "require_kind",
    "require_wire",
]
