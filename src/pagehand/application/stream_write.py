"""Outbound frame boundary — payload validation and local writability (ADR 0067).

Split out of ``application.streams`` so the service stays a thin owner and the
write boundary has one home. No I/O and no transport: ``send`` validates here and
then asks the session's ``StreamTransmitter``; a text frame must be valid UTF-8
because a routed socket sends it as a string.
"""

from __future__ import annotations

import base64
import binascii

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.stream import StreamBounds, StreamConnection, stream_error, stream_limit
from pagehand.domain.stream_bounds import OPCODES


def outbound_payload(
    text: str | None,
    base64_value: str | None,
    opcode: str | None,
    bounds: StreamBounds,
) -> tuple[bytes, str]:
    """Exactly one of text/base64, an allowlisted opcode and a bounded payload."""
    if (text is None) == (base64_value is None):
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "send requires exactly one of text or base64",
            details={"allowed": ["text", "base64"]},
        )
    resolved = "text" if text is not None else "binary"
    if opcode is not None:
        if not isinstance(opcode, str) or opcode not in OPCODES:
            raise stream_error("opcode is not allowlisted", param="opcode", allowed=list(OPCODES))
        resolved = opcode
    payload = _decode_text(text) if text is not None else _decode_base64(base64_value, bounds)
    if len(payload) > bounds.payload_cap:
        raise stream_limit("payload", len(payload), bounds.payload_cap)
    if resolved == "text":
        # A routed socket sends a str for a text frame; bytes that are not
        # UTF-8 cannot become one, so refuse before the wire (ADR 0067).
        try:
            payload.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise stream_error("text payload is not valid UTF-8", param="base64") from exc
    return payload, resolved


def require_writable(connection: StreamConnection) -> None:
    """SSE is read-only and a closed stream never accepts another local frame."""
    if connection.kind != "ws":
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "SSE connections are read-only; send is not available",
            details={"connection_id": connection.connection_id, "kind": connection.kind},
        )
    if connection.closed:
        raise PageHandError(
            ErrorCode.NETWORK_STREAM_CLOSED,
            "stream is closed; the frame was not sent",
            details={
                "connection_id": connection.connection_id,
                "reason": connection.close_reason,
            },
            retryable=False,
        )


def _decode_text(text: str | None) -> bytes:
    if not isinstance(text, str):
        raise stream_error("text must be a string", param="text")
    return text.encode("utf-8")


def _decode_base64(value: str | None, bounds: StreamBounds) -> bytes:
    if not isinstance(value, str):
        raise stream_error("base64 must be a string", param="base64")
    maximum = 4 * ((bounds.payload_cap + 2) // 3) + 4
    if len(value) > maximum:
        raise stream_limit("base64", len(value), maximum)
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise stream_error("base64 is not valid", param="base64") from exc


__all__ = ["outbound_payload", "require_writable"]
