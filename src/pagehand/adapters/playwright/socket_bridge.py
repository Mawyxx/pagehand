"""Playwright WebSocket route bridge — one producer, one wire edge (ADR 0067).

Playwright 1.61 routes every page-created socket through
``context.route_web_socket``; the handler gets a ``WebSocketRoute`` whose
``connect_to_server()`` returns the server-side handle. The bridge connects the
two and installs one producer per direction:

- page → server: ``route.on_message`` → ``server.send`` → record ``sent``;
- server → page: ``server.on_message`` → ``route.send`` → record ``received``;
- agent frame: ``SocketWire.transmit`` → ``server.send`` only. The application
  appends that frame, so an accepted agent frame is never recorded twice.

Frames flow through ``StreamSink`` into ``NetworkIngest`` and the one
``StreamStore``; the bridge keeps no queue and no buffer. Forwarding comes
before recording, so a refused forward leaves no frame behind.

Without a route surface (no ``route_web_socket`` on the context or a refused
install) the bridge only observes the page ``websocket`` event and reports
``transport="observe"``; ``transmit``/``close`` then raise
``NETWORK_TRANSMIT_UNAVAILABLE`` instead of inventing a local write.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from playwright.async_api import Error as PlaywrightError

from pagehand.adapters.playwright import network_map as net
from pagehand.adapters.playwright.socket_sink import StreamSink
from pagehand.adapters.playwright.socket_wire import SocketWire, WireConnection, subscribe
from pagehand.ports.network import NetworkIngestPort, NetworkTarget
from pagehand.ports.streams import CloseResult, TransmitResult

WS_PATTERN = "**/*"
_REMOTE_CLOSE = "remote_close"
_SESSION_CLOSE = "session_close"
_PageListener = tuple[Any, str, Callable[..., object]]


class RouteWebSocketBridge:
    def __init__(
        self,
        ingest: NetworkIngestPort,
        session: NetworkTarget,
        *,
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        self._session = session
        self._sink = StreamSink(ingest, session, now_ms=now_ms)
        self._wire = SocketWire(session.session_id, self._sink)
        self._page_listeners: list[_PageListener] = []
        self._closed = False

    # -- counters ----------------------------------------------------------

    @property
    def failures(self) -> int:
        return self._sink.failures

    @property
    def dropped(self) -> int:
        return self._sink.dropped

    @property
    def capped(self) -> int:
        return self._sink.capped

    @property
    def routed(self) -> bool:
        """True when the engine accepted the route, so real transmit exists."""
        return self._wire.routed

    def note_drop(self) -> None:
        """Count one dropped callback (the recorder's response-without-request)."""
        self._sink.note_drop()

    def capabilities(self) -> dict[str, object]:
        return self._wire.capabilities()

    # -- lifecycle ---------------------------------------------------------

    async def attach(self, page: Any) -> None:
        """Install the context route once; else observe the page socket."""
        if self._wire.routed or self._page_listeners or self._closed:
            return
        context = getattr(page, "context", None)
        install = getattr(context, "route_web_socket", None)
        if context is None or not callable(install):
            self._observe(page)
            return
        try:
            await install(WS_PATTERN, self._handler)
        except PlaywrightError:
            # No working route surface = observe-only adapter, never a silent
            # local-write path (ADR 0067).
            self._observe(page)
            return
        self._wire.mark_routed()

    def unbind(self) -> None:
        """Stop producing now; the store keeps the session's tombstones."""
        self.shutdown()

    def shutdown(self) -> None:
        """Synchronous teardown for a close hook: tombstone, detach, cancel."""
        if self._closed:
            return
        self._closed = True
        self._wire.mark_closed()
        for connection_id in list(self._wire.connections):
            self._sink.close(connection_id, _SESSION_CLOSE)
        for page, event, handler in self._page_listeners:
            net.drop_listener(page, event, handler)
        self._page_listeners.clear()
        for entry in list(self._wire.connections.values()):
            self._drop_listeners(entry)
        self._wire.connections.clear()

    # -- producers ---------------------------------------------------------

    def _observe(self, page: Any) -> None:
        """Fallback: page-level ``websocket`` events, recorded, never sent."""
        handler = self._on_observed_socket
        net.listen(page, "websocket", handler)
        self._page_listeners.append((page, "websocket", handler))

    def _on_observed_socket(self, websocket: Any) -> None:
        if self._closed:
            self._sink.note_drop()
            return
        connection_id = self._sink.next_id()
        listeners: list[tuple[str, Callable[..., object]]] = []
        for event, direction in (("framesent", "sent"), ("framereceived", "received")):
            handler = self._observed_frame(connection_id, direction)
            net.listen(websocket, event, handler)
            listeners.append((event, handler))
        close_handler = self._observed_close(connection_id)
        net.listen(websocket, "close", close_handler)
        listeners.append(("close", close_handler))
        self._wire.add(connection_id, websocket, listeners=listeners)
        self._sink.open(connection_id, net.text(getattr(websocket, "url", "")))

    async def _handler(self, route: Any) -> None:
        """The context route handler: bind one route to one connection id."""
        if self._closed:
            await self._wire.close_peer(route, None, "")
            return
        try:
            self._bind_route(route)
        except PlaywrightError:
            # The engine refused the route; the connection is not registered.
            self._sink.note_failure()

    def _bind_route(self, route: Any) -> None:
        connection_id = self._sink.next_id()
        server = self._connect(route)
        self._wire.add(connection_id, route, server)
        self._sink.open(connection_id, net.text(getattr(route, "url", "")))
        # Only ``on_message`` is registered. Registering ``on_close`` on either
        # side makes Playwright 1.61 raise KeyError('code') inside its own close
        # listener, which then poisons ``BrowserContext.close`` — so a wire
        # close is discovered by the next refused write instead (ADR 0067).
        subscribe(route, "on_message", self._route_message(connection_id))
        if server is not None:
            subscribe(server, "on_message", self._server_message(connection_id))

    def _connect(self, route: Any) -> Any | None:
        """The server-side handle; ``None`` means this socket cannot be written."""
        connect = getattr(route, "connect_to_server", None)
        if not callable(connect):
            return None
        try:
            return connect()
        except PlaywrightError:
            # No server handle: still observable, but transmit reports it.
            self._sink.note_failure()
            return None

    # -- wire port ---------------------------------------------------------

    async def transmit(
        self,
        session_id: str,
        connection_id: str,
        payload: bytes,
        opcode: str,
    ) -> TransmitResult:
        return await self._wire.transmit(session_id, connection_id, payload, opcode)

    async def close(
        self,
        session_id: str,
        connection_id: str,
        code: int | None,
        reason: str | None,
    ) -> CloseResult:
        """``StreamTransmitter.close``: the wire close, not bridge teardown."""
        return await self._wire.close(session_id, connection_id, code, reason)

    # -- callbacks ---------------------------------------------------------

    def _observed_frame(self, connection_id: str, direction: str) -> Callable[[object], None]:
        def on_frame(payload: object) -> None:
            if self._closed:
                self._sink.note_drop()
                return
            self._sink.frame(connection_id, direction, payload)

        return on_frame

    def _observed_close(self, connection_id: str) -> Callable[..., None]:
        def on_closed(*_: object) -> None:
            # A closed socket must not keep feeding listeners into the store.
            self._detach_connection(connection_id)
            self._sink.close(connection_id, _REMOTE_CLOSE)

        return on_closed

    def _route_message(self, connection_id: str) -> Callable[[object], None]:
        """page → server: forward first, record ``sent`` only when it went out."""

        def on_message(payload: object) -> None:
            entry = self._live(connection_id, need_server=True)
            if entry is None:
                return
            if self._wire.forward(entry.server, payload):
                self._sink.frame(connection_id, "sent", payload)

        return on_message

    def _server_message(self, connection_id: str) -> Callable[[object], None]:
        """server → page: forward first, record ``received`` only when delivered."""

        def on_message(payload: object) -> None:
            entry = self._live(connection_id, need_server=False)
            if entry is None:
                return
            if self._wire.forward(entry.page, payload):
                self._sink.frame(connection_id, "received", payload)

        return on_message

    # -- internals ---------------------------------------------------------

    def _live(self, connection_id: str, *, need_server: bool) -> WireConnection | None:
        entry = self._wire.get(connection_id)
        if self._closed or entry is None or (need_server and entry.server is None):
            self._sink.note_drop()
            return None
        return entry

    def _drop_listeners(self, entry: WireConnection) -> None:
        for event, handler in entry.listeners:
            net.drop_listener(entry.page, event, handler)

    def _detach_connection(self, connection_id: str) -> None:
        entry = self._wire.get(connection_id)
        if entry is not None:
            self._drop_listeners(entry)
            entry.listeners.clear()


__all__ = ["RouteWebSocketBridge", "WS_PATTERN"]
