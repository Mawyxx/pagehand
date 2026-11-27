"""Stream bounds, boundary checks and lossless payload paging (A42, NETWORK.md §4).

Kept beside ``domain.stream`` (A11) so the ring stays a data structure and one
module owns every numeric/kinds check + the ``payload_offset`` math the service
reuses. Values are NETWORK.md §9; no I/O and no clock.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypeVar

from pagehand.domain.errors import ErrorCode, PageHandError

KINDS = ("ws", "sse")
WIRES = ("ws", "sse")
DIRECTIONS = ("sent", "received")
OPCODES = ("text", "binary")

_Int = TypeVar("_Int", bound=int)


@dataclass(frozen=True, slots=True)
class StreamBounds:
    """Stream limits — data only; every check runs at the boundary (A42)."""

    frames: int = 1_000
    frames_cap: int = 5_000
    payload_default: int = 65_536
    payload_cap: int = 524_288
    page_default: int = 200
    page_max: int = 1_000
    connection_bytes: int = 16_777_216
    connection_bytes_cap: int = 67_108_864
    connections: int = 128
    url_max: int = 8_000
    id_max: int = 512
    tab_max: int = 256
    event_max: int = 256
    event_id_max: int = 512
    uid_max: int = 512
    close_code_min: int = 1_000
    close_code_max: int = 4_999
    close_reason_max: int = 512

    def check_frames(self, value: int | None) -> int:
        return bounded_int("frames", self.frames if value is None else value, 1, self.frames_cap)

    def check_payload(self, value: int | None) -> int:
        return bounded_int(
            "payload_limit", self.payload_default if value is None else value, 1, self.payload_cap
        )

    def check_page(self, value: int | None) -> int:
        return bounded_int("limit", self.page_default if value is None else value, 1, self.page_max)

    def check_connection_bytes(self, value: int | None) -> int:
        return bounded_int(
            "connection_bytes",
            self.connection_bytes if value is None else value,
            1,
            self.connection_bytes_cap,
        )

    def check_close_code(self, value: int | None) -> int | None:
        if value is None:
            return None
        return bounded_int("code", value, self.close_code_min, self.close_code_max)

    def check_reason(self, value: str | None) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise stream_error("reason must be a string", param="reason")
        if len(value) > self.close_reason_max:
            raise stream_limit("reason", len(value), self.close_reason_max)
        return value


@dataclass(frozen=True, slots=True)
class PayloadPage:
    """One lossless segment of a stored payload; ``next_offset`` drives the cursor."""

    data: bytes
    offset: int
    limit: int
    next_offset: int | None
    truncated: bool
    total_bytes: int
    stored_truncated: bool


def stream_error(message: str, **details: object) -> PageHandError:
    return PageHandError(ErrorCode.SCHEMA_INVALID, message, details=details)


def stream_limit(param: str, value: object, maximum: int, **extra: object) -> PageHandError:
    payload: dict[str, object] = {"param": param, "value": value, "max": maximum}
    payload.update(extra)
    return PageHandError(ErrorCode.LIMIT_EXCEEDED, f"{param} exceeds its bound", details=payload)


def bounded_int(param: str, value: object, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise stream_error(f"{param} must be an integer", param=param, value=value)
    if value < low or value > high:
        raise stream_limit(param, value, high, min=low)
    return value


def bounded_text(param: str, value: object, maximum: int, *, optional: bool = False) -> str | None:
    if value is None and optional:
        return None
    if not isinstance(value, str) or not value:
        raise stream_error(f"{param} must be a non-empty string", param=param)
    if len(value) > maximum:
        raise stream_limit(param, len(value), maximum)
    return value


def require_connection_id(value: object, maximum: int = 512) -> str:
    """One boundary owner for stream ids; the ceiling is inclusive."""
    if not isinstance(value, str) or not value or len(value) > maximum:
        raise stream_error(
            f"connection_id must be a non-empty string of at most {maximum} characters",
            param="connection_id",
        )
    return value


def require_kind(value: object) -> str:
    if not isinstance(value, str) or value not in KINDS:
        raise stream_error("kind is not allowlisted", param="kind", allowed=list(KINDS))
    return value


def require_wire(value: object) -> str:
    """The producer that observed a frame: a page socket or an SSE event source."""
    if not isinstance(value, str) or value not in WIRES:
        raise stream_error("wire is not allowlisted", param="wire", allowed=list(WIRES))
    return value


def page_payload(
    payload: bytes,
    *,
    payload_limit: int | None = None,
    payload_offset: int = 0,
    bounds: StreamBounds | None = None,
) -> PayloadPage:
    """Return one lossless segment; concatenating pages reproduces the payload."""
    limits = bounds or StreamBounds()
    limit = limits.check_payload(payload_limit)
    if (
        isinstance(payload_offset, bool)
        or not isinstance(payload_offset, int)
        or payload_offset < 0
    ):
        raise stream_error("payload_offset must be a non-negative integer", param="payload_offset")
    if payload_offset > len(payload):
        raise stream_error(
            "payload_offset is beyond the stored payload",
            param="payload_offset",
            max=len(payload),
        )
    offset = payload_offset
    segment = payload[offset : offset + limit]
    consumed = offset + len(segment)
    next_offset = consumed if consumed < len(payload) else None
    return PayloadPage(
        data=segment,
        offset=offset,
        limit=limit,
        next_offset=next_offset,
        truncated=next_offset is not None,
        total_bytes=len(payload),
        stored_truncated=False,
    )


__all__ = [
    "DIRECTIONS",
    "KINDS",
    "OPCODES",
    "WIRES",
    "PayloadPage",
    "StreamBounds",
    "bounded_int",
    "bounded_text",
    "page_payload",
    "require_connection_id",
    "require_kind",
    "require_wire",
    "stream_error",
    "stream_limit",
]
