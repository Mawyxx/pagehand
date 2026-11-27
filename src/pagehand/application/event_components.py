"""Per-session network component claims for the event ring.

Why separate: `EventService` owns the ring and push/pull; the network claim is a
small per-session fact set (ingest wired vs browser signal bound). Keeping it
here stops the ring file from creeping past the size cap (A11) and keeps the
direct-`EventService` unavailable value as the default.
"""

from __future__ import annotations

_UNAVAILABLE_NETWORK = "unavailable: browser adapter exposes no network event signal"


class NetworkBindings:
    """Request/response truth per session: wired ingest and/or bound signal."""

    def __init__(self) -> None:
        self._ingest: set[str] = set()
        self._signal: set[str] = set()

    def bind_ingest(self, session_id: str) -> None:
        self._ingest.add(session_id)

    def bind_signal(self, session_id: str) -> None:
        self._signal.add(session_id)

    def release(self, session_id: str) -> None:
        self._ingest.discard(session_id)
        self._signal.discard(session_id)

    def components(self, session_id: str | None) -> dict[str, str]:
        wired = session_id is not None and session_id in self._ingest
        bound = session_id is not None and session_id in self._signal
        network = "available" if wired or bound else _UNAVAILABLE_NETWORK
        return {
            "request": network,
            "response": network,
            "network_ingest": "wired" if wired else "not_wired",
            "network_signal": "bound" if bound else "not_bound",
        }


__all__ = ["NetworkBindings"]
