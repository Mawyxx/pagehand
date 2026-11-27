"""Network event recorders — request/response kinds and the ingest bindings.

Why split: these are the only recorders whose values come from the network
recorder bridge, and the bindings are its lifecycle. Keeping them beside the
event ring (not inside it) keeps ``application/events.py`` inside the A11 size
limit without moving the single sequence or the coalescing owner. URLs are
redacted here like every other event value (ADR 0060).
"""

from __future__ import annotations

from collections.abc import Callable

from pagehand.application.event_components import NetworkBindings
from pagehand.application.session import Session
from pagehand.domain.events import EventKind, PageEvent
from pagehand.domain.redact import redact_url


class EventNetworkMixin:
    """Network-owned recorders; the ring owner still assigns the sequence."""

    _network: NetworkBindings
    _emit: Callable[[Session, EventKind, dict[str, object]], PageEvent | None]

    def record_request(
        self, session: Session, request_id: str, method: str, url: str, resource_type: str
    ) -> PageEvent | None:
        return self._emit(
            session,
            EventKind.REQUEST,
            {
                "session_id": session.session_id,
                "tab_id": session.tab_id,
                "request_id": request_id,
                "method": method,
                "url": redact_url(url),
                "resource_type": resource_type,
            },
        )

    def record_response(
        self, session: Session, request_id: str, status: int, mime_type: str
    ) -> PageEvent | None:
        return self._emit(
            session,
            EventKind.RESPONSE,
            {
                "session_id": session.session_id,
                "tab_id": session.tab_id,
                "request_id": request_id,
                "status": status,
                "mime_type": mime_type,
            },
        )

    def bind_network_ingest(self, session_id: str) -> None:
        self._network.bind_ingest(session_id)

    def bind_network_signal(self, session_id: str) -> None:
        self._network.bind_signal(session_id)

    def release_network(self, session_id: str) -> None:
        self._network.release(session_id)

    def network_components(self, session_id: str | None = None) -> dict[str, str]:
        return self._network.components(session_id)


__all__ = ["EventNetworkMixin"]
