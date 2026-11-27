"""SSE registration — an observed response becomes one honest stream (ADR 0068).

The CDP ``Network.eventSourceMessageReceived`` producer (ADR 0068) promotes the
capture state only after a verified 1:1 URL+mime link; until then the response
registers an ``sse`` connection with ``capture="unavailable"`` and a named
reason. The helper keeps no buffer and never invents an event; ``opened_ms`` uses
the session's last observed timestamp because ingest owns no clock (A11).
"""

from __future__ import annotations

from pagehand.application.session import Session
from pagehand.domain.network import NetworkRecord
from pagehand.domain.network_ingest_types import is_sse_mime
from pagehand.domain.stream import CAPTURE_UNAVAILABLE, SSE_CAPTURE_REASON
from pagehand.domain.stream_bounds import require_connection_id
from pagehand.ports.streams import StreamStore


def register_sse(
    streams: StreamStore,
    session: Session,
    record: NetworkRecord,
    *,
    capture_reason: str | None = None,
) -> None:
    """Register one observed SSE response; a duplicate observation is a no-op."""
    if not is_sse_mime(record.mime_type):
        return
    target = require_connection_id(record.request_id)
    if streams.lookup(session.session_id, target) is not None:
        return
    streams.open(
        session.session_id,
        target,
        tab_id=record.tab_id or session.tab_id,
        kind="sse",
        url=record.final_url or record.url,
        opened_ms=session.last_seen_ms,
        capture=CAPTURE_UNAVAILABLE,
        capture_reason=capture_reason or SSE_CAPTURE_REASON,
    )


def promote_capture(
    streams: StreamStore,
    session_id: str,
    connection_id: str,
    capture: str,
    reason: str | None = None,
) -> dict[str, object]:
    """ADR 0068: the one promotion call; the store owns the legality rules."""
    target = require_connection_id(connection_id)
    return streams.promote_capture(session_id, target, capture, reason).to_dict()


__all__ = ["promote_capture", "register_sse"]
