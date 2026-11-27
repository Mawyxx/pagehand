"""Stream frame read model — one agent-visible row per stored frame (ADR 0060).

Kept beside ``application.streams`` (A11). Values are complete and unmasked;
``payload_offset`` pages a long payload losslessly and a segment that splits a
multi-byte character falls back to base64 instead of inventing replacements.
No second buffer: every row is rendered from the one stored ``StreamFrame``.
``delivery_fields`` renders the one delivery block a write returns (ADR 0067).
"""

from __future__ import annotations

import base64
from collections.abc import Mapping, Sequence

from pagehand.domain.stream import StreamBounds, StreamFrame
from pagehand.domain.stream_bounds import page_payload

DELIVERY_TRANSMITTED = "transmitted"
DELIVERY_SOCKET_CLOSED = "socket_closed"
DELIVERY_SOCKET_ALREADY_CLOSED = "socket_already_closed"


def delivery_fields(
    *,
    transmitted: bool,
    socket_closed: bool,
    delivery: str,
    transport: str,
) -> dict[str, object]:
    """One agent-visible delivery block for a write the wire accepted (ADR 0067).

    ``recorded`` says the frame/close is stored; ``transmitted``/``socket_closed``
    say what the wire did; ``transport`` names the engine surface that did it.
    """
    return {
        "recorded": True,
        "transmitted": transmitted,
        "socket_closed": socket_closed,
        "delivery": delivery,
        "transport": transport,
    }


def payload_was_cut(frame: StreamFrame) -> bool:
    if frame.payload_truncated:
        return True
    return frame.payload is not None and frame.bytes > len(frame.payload)


def _unavailable_reason(frame: StreamFrame, include_payload: bool) -> str:
    """One honest reason per row: a capped event is not a missing capture."""
    if frame.payload_cap_exceeded:
        return "payload_cap"
    return "not_captured" if frame.payload is None else "payload_not_requested"


def encode_payload(opcode: str, data: bytes) -> tuple[str, str]:
    if opcode == "text":
        try:
            return data.decode("utf-8"), "utf8"
        except UnicodeDecodeError:
            return base64.b64encode(data).decode("ascii"), "base64"
    return base64.b64encode(data).decode("ascii"), "base64"


def event_index(rows: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    """The SSE event index: identity and size only, never a second payload copy."""
    return [
        {
            "seq": row["seq"],
            "id": row["id"],
            "event": row["event"],
            "data_bytes": row["data_bytes"],
        }
        for row in rows
    ]


def frame_row(
    frame: StreamFrame,
    *,
    include_payload: bool,
    payload_limit: int | None,
    payload_offset: int,
    bounds: StreamBounds,
) -> dict[str, object]:
    """Render one frame; metadata stays truthful even when payload is omitted."""
    row: dict[str, object] = {
        "seq": frame.seq,
        "uid": frame.uid,
        "connection_id": frame.connection_id,
        "wire": frame.wire,
        "direction": frame.direction,
        "opcode": frame.opcode,
        "bytes": frame.bytes,
        "at_ms": frame.at_ms,
        "event": frame.event,
        "id": frame.event_id,
        "data_bytes": frame.bytes if frame.event is not None else None,
        "payload_bytes": frame.payload_bytes,
        "payload_total_bytes": frame.bytes,
        "payload_available": frame.payload is not None,
        "payload_truncated": payload_was_cut(frame),
        "payload_cap_exceeded": frame.payload_cap_exceeded,
        "payload": None,
        "payload_encoding": None,
        "payload_offset": 0,
        "payload_limit": None,
        "next_payload_offset": None,
        "truncated": False,
    }
    if not include_payload or frame.payload is None:
        row["payload_unavailable_reason"] = _unavailable_reason(frame, include_payload)
        return row
    page = page_payload(
        frame.payload,
        payload_limit=payload_limit,
        payload_offset=payload_offset,
        bounds=bounds,
    )
    data, encoding = encode_payload(frame.opcode, page.data)
    row.update(
        {
            "payload": data,
            "payload_encoding": encoding,
            "payload_offset": page.offset,
            "payload_limit": page.limit,
            "next_payload_offset": page.next_offset,
            "truncated": page.truncated,
        }
    )
    return row


__all__ = [
    "DELIVERY_SOCKET_ALREADY_CLOSED",
    "DELIVERY_SOCKET_CLOSED",
    "DELIVERY_TRANSMITTED",
    "delivery_fields",
    "encode_payload",
    "event_index",
    "frame_row",
    "payload_was_cut",
]
