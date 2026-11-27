"""Stream ports — one bounded frame owner and one outbound socket edge (ARCH-M4 §5).

Declarations only. The production store adapter is ``adapters/memory/streams.py``;
the production transmitter is the Playwright route bridge
(``adapters/playwright/socket_bridge.py``). ``application.streams.StreamService``
owns paging, send/close and the metadata-only audit around both: it asks
``StreamTransmitter`` first and records only what the wire accepted (ADR 0067).
``NetworkIngest`` writes frames through the same store, so ``page_ws`` and the ws
record read one store (no second buffer).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pagehand.domain.stream import FramePage, StreamConnection, StreamFrame

TRANSPORT_ROUTE = "browser_route"
TRANSPORT_OBSERVE = "observe"


@dataclass(frozen=True, slots=True)
class TransmitResult:
    """One accepted wire frame: the adapter forwarded it, the app records it."""

    accepted: bool
    transport: str
    bytes: int
    opcode: str


@dataclass(frozen=True, slots=True)
class CloseResult:
    """One close attempt; ``wire_closed`` says the socket was already gone."""

    accepted: bool
    transport: str
    code: int | None = None
    reason: str = ""
    wire_closed: bool = False


class StreamTransmitter(Protocol):
    """Outbound WebSocket edge (ADR 0067) — one owner per live session.

    ``transmit`` forwards one frame to the real server and reports whether the
    wire accepted it; it never writes a frame. ``close`` closes the socket and
    reports whether the engine accepted the close. ``capabilities`` says which
    engine surface is installed, so a caller can refuse instead of pretending.
    """

    async def transmit(
        self,
        session_id: str,
        connection_id: str,
        payload: bytes,
        opcode: str,
    ) -> TransmitResult: ...

    async def close(
        self,
        session_id: str,
        connection_id: str,
        code: int | None,
        reason: str | None,
    ) -> CloseResult: ...

    def capabilities(self) -> dict[str, object]: ...


class StreamCounter(Protocol):
    """Id-only association owner that republishes the one frame count (T-866)."""

    def sync(self, session_id: str, connection_id: str) -> None: ...


class StreamStore(Protocol):
    def open(
        self,
        session_id: str,
        connection_id: str,
        *,
        tab_id: str,
        kind: str,
        url: str,
        opened_ms: int,
        capture: str = "available",
        capture_reason: str | None = None,
    ) -> StreamConnection: ...

    def lookup(self, session_id: str, connection_id: str) -> StreamConnection | None: ...

    def get(self, session_id: str, connection_id: str) -> StreamConnection: ...

    def list(
        self,
        session_id: str,
        *,
        kind: str | None = None,
        since_seq: int | None = None,
    ) -> tuple[StreamConnection, ...]: ...

    def append(
        self,
        session_id: str,
        connection_id: str,
        *,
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
    ) -> StreamFrame: ...

    def promote_capture(
        self,
        session_id: str,
        connection_id: str,
        capture: str,
        reason: str | None = None,
    ) -> StreamConnection: ...

    def frames(
        self,
        session_id: str,
        connection_id: str,
        *,
        since_seq: int = 0,
        limit: int | None = None,
    ) -> FramePage: ...

    def close(
        self,
        session_id: str,
        connection_id: str,
        *,
        code: int | None = None,
        reason: str | None = None,
    ) -> tuple[StreamConnection, bool]: ...

    def release(self, session_id: str) -> None: ...


__all__ = [
    "TRANSPORT_OBSERVE",
    "TRANSPORT_ROUTE",
    "CloseResult",
    "StreamCounter",
    "StreamStore",
    "StreamTransmitter",
    "TransmitResult",
]
