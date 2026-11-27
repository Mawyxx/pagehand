"""Socket wire — the transmit/close edge over routed WebSocket handles (ADR 0067).

The bridge resolves Playwright handles; this module owns what may be done with
them. ``transmit`` forwards one frame to the server and writes nothing: the
application records the frame afterwards, so an accepted agent frame is never
recorded twice. ``close`` issues the server-side close first and then the page
side. A connection with no routed server handle raises
``NETWORK_TRANSMIT_UNAVAILABLE``; a wire that is already gone raises
``NETWORK_STREAM_CLOSED`` with the cause. Connection ids are the sink ordinals,
never an object address.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from playwright.async_api import Error as PlaywrightError

from pagehand.adapters.playwright.socket_sink import StreamSink
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.streams import (
    TRANSPORT_OBSERVE,
    TRANSPORT_ROUTE,
    CloseResult,
    TransmitResult,
)


@dataclass(slots=True)
class WireConnection:
    """One live connection: a route (+ server handle) or an observed socket."""

    connection_id: str
    page: Any
    server: Any = None
    listeners: list[tuple[str, Callable[..., object]]] = field(default_factory=list)
    wire_closed: bool = False


def subscribe(source: Any, name: str, handler: Callable[..., object]) -> None:
    """Call ``on_message``/``on_close`` when the handle offers it."""
    register = getattr(source, name, None)
    if callable(register):
        register(handler)


def close_code(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def close_reason(value: object) -> str:
    return value if isinstance(value, str) else ""


class SocketWire:
    """Connection table plus the two write operations the port promises."""

    def __init__(self, session_id: str, sink: StreamSink) -> None:
        self._session_id = session_id
        self._sink = sink
        self._connections: dict[str, WireConnection] = {}
        self._routed = False
        self._closed = False

    # -- state -------------------------------------------------------------

    @property
    def connections(self) -> dict[str, WireConnection]:
        return self._connections

    @property
    def routed(self) -> bool:
        return self._routed

    def mark_routed(self) -> None:
        self._routed = True

    def mark_closed(self) -> None:
        self._closed = True

    def add(
        self,
        connection_id: str,
        page: Any,
        server: Any | None = None,
        listeners: list[tuple[str, Callable[..., object]]] | None = None,
    ) -> WireConnection:
        entry = WireConnection(
            connection_id=connection_id,
            page=page,
            server=server,
            listeners=listeners or [],
        )
        self._connections[connection_id] = entry
        return entry

    def get(self, connection_id: str) -> WireConnection | None:
        return self._connections.get(connection_id)

    def capabilities(self) -> dict[str, object]:
        return {
            "transport": TRANSPORT_ROUTE if self._routed else TRANSPORT_OBSERVE,
            "can_send": self._routed,
            "can_close": self._routed,
        }

    # -- writes ------------------------------------------------------------

    async def transmit(
        self,
        session_id: str,
        connection_id: str,
        payload: bytes,
        opcode: str,
    ) -> TransmitResult:
        """Forward one frame to the server; never write a frame here."""
        entry = self._entry(connection_id, session_id)
        if entry.wire_closed:
            raise self._closed_error(connection_id)
        message: str | bytes = payload.decode("utf-8") if opcode == "text" else payload
        try:
            entry.server.send(message)
        except PlaywrightError as exc:
            # The engine refused the frame: the wire is gone, so tombstone the
            # connection once here (no on_close handler exists — Playwright
            # 1.61 raises KeyError('code') in its own close listener).
            self.mark_wire_closed(connection_id)
            raise self._closed_error(connection_id, cause="send_refused") from exc
        return TransmitResult(
            accepted=True,
            transport=TRANSPORT_ROUTE,
            bytes=len(payload),
            opcode=opcode,
        )

    def mark_wire_closed(self, connection_id: str, reason: str = "wire_closed") -> None:
        """Record the terminal state the wire just proved (idempotent)."""
        entry = self._connections.get(connection_id)
        if entry is not None:
            entry.wire_closed = True
        self._sink.close(connection_id, reason)

    async def close(
        self,
        session_id: str,
        connection_id: str,
        code: int | None,
        reason: str | None,
    ) -> CloseResult:
        """Close the server side, then the page side; report what was issued."""
        entry = self._entry(connection_id, session_id)
        if entry.wire_closed:
            return CloseResult(
                accepted=False,
                transport=TRANSPORT_ROUTE,
                code=code,
                reason=reason or "",
                wire_closed=True,
            )
        accepted = await self.close_peer(entry.server, code, reason)
        if accepted:
            await self.close_peer(entry.page, code, reason)
        entry.wire_closed = True
        return CloseResult(
            accepted=accepted,
            transport=TRANSPORT_ROUTE,
            code=code,
            reason=reason or "",
            wire_closed=not accepted,
        )

    # -- forwarding --------------------------------------------------------

    def forward(self, handle: Any, payload: object) -> bool:
        """Forward first: a refused forward returns False and records nothing."""
        send = getattr(handle, "send", None)
        if not callable(send):
            self._sink.note_failure()
            return False
        try:
            send(payload)
        except PlaywrightError:
            self._sink.note_failure()
            return False
        return True

    async def close_peer(self, handle: Any, code: object, reason: object) -> bool:
        """Issue a peer close; the engine may implement it sync or async."""
        close = getattr(handle, "close", None)
        if not callable(close):
            return False
        try:
            result = close(code=close_code(code), reason=close_reason(reason))
            if inspect.isawaitable(result):
                await result
        except PlaywrightError:
            self._sink.note_failure()
            return False
        return True

    # -- internals ---------------------------------------------------------

    def _entry(self, connection_id: str, session_id: str) -> WireConnection:
        """Resolve a writable connection or fail closed with a named error."""
        entry = self._connections.get(connection_id) if session_id == self._session_id else None
        if self._closed or entry is None or entry.server is None or not self._routed:
            raise PageHandError(
                ErrorCode.NETWORK_TRANSMIT_UNAVAILABLE,
                "no routed WebSocket handle exists for this connection",
                details={
                    "connection_id": connection_id,
                    "transport": TRANSPORT_ROUTE if self._routed else TRANSPORT_OBSERVE,
                },
                retryable=False,
            )
        return entry

    def _closed_error(self, connection_id: str, *, cause: str = "wire_closed") -> PageHandError:
        return PageHandError(
            ErrorCode.NETWORK_STREAM_CLOSED,
            "socket is closed; the frame was not sent",
            details={"connection_id": connection_id, "cause": cause},
            retryable=False,
        )


__all__ = [
    "SocketWire",
    "WireConnection",
    "close_code",
    "close_reason",
    "subscribe",
]
