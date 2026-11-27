"""SSE frame construction — one ``IngestFrame`` per CDP event (ADR 0068).

The shape is fixed by the read model: ``wire="sse"``, ``direction="received"``,
``opcode="text"``, the event name (``message`` when CDP reports none), the SSE
id when present, the UTF-8 payload, and ``uid="sse:<record>:<ordinal>"``. The
per-kind payload cap is applied here as metadata: an oversized event keeps its
identity and size with ``payload=None`` and ``payload_cap_exceeded=True`` —
truncation is never invented (A42). No I/O: the bridge writes the value.
"""

from __future__ import annotations

from pagehand.domain.network_ingest_types import IngestFrame


def sse_frame(
    record_id: str,
    index: int,
    event_name: str | None,
    event_id: str | None,
    data: str,
    at_ms: int,
    *,
    cap: int,
) -> IngestFrame:
    """Build the one frame for an accepted event; the caller stores it."""
    payload = data.encode("utf-8")
    exceeded = len(payload) > cap
    return IngestFrame(
        connection_id=record_id,
        size=len(payload),
        direction="received",
        opcode="text",
        payload=None if exceeded else payload,
        at_ms=at_ms,
        event=event_name or "message",
        event_id=event_id,
        uid=f"sse:{record_id}:{index}",
        wire="sse",
        payload_cap_exceeded=exceeded,
    )


__all__ = ["sse_frame"]
