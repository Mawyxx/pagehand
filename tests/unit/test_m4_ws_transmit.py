"""Route WebSocket transmit/close — T-942…T-950 (ADR 0067).

Fake ``WebSocketRoute``/server doubles prove the one producer per direction, the
forward-before-record order, the named failures and the close ordering. No real
browser is used here; ``tests/integration/test_m4_ws_transmit.py`` proves the
same contract against a stdlib WebSocket server when the smoke flag is on.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from playwright.async_api import Error as PlaywrightError

from pagehand.adapters.memory.network import InMemoryNetworkRecorder
from pagehand.adapters.memory.streams import InMemoryStreamStore
from pagehand.adapters.playwright.socket_bridge import RouteWebSocketBridge
from pagehand.application.audit import AuditLog
from pagehand.application.events import EventService
from pagehand.application.network_ingest import NetworkIngest
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.stream_transmit import TransmitterRegistry
from pagehand.application.streams import StreamService
from pagehand.domain.errors import ErrorCode, PageHandError
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator
from tests.fakes.streams import FakeTransmitter


class FakeServer:
    """The server-side ``WebSocketRoute`` handle ``connect_to_server`` returns."""

    def __init__(self) -> None:
        self.sent: list[object] = []
        self.closed: list[tuple[int | None, str | None]] = []
        self.message: Callable[[object], Any] | None = None
        self.close_handler: Callable[..., Any] | None = None
        self.raise_on_send = False
        self.raise_on_close = False

    def send(self, message: object) -> None:
        if self.raise_on_send:
            raise PlaywrightError("send refused")
        self.sent.append(message)

    def close(self, code: int | None = None, reason: str | None = None) -> None:
        if self.raise_on_close:
            raise PlaywrightError("close refused")
        self.closed.append((code, reason))

    def on_message(self, handler: Callable[[object], Any]) -> None:
        self.message = handler

    def on_close(self, handler: Callable[..., Any]) -> None:
        self.close_handler = handler


class FakeRoute:
    """One page-side routed socket; ``send`` delivers to the page."""

    def __init__(self, url: str = "wss://app.test/socket") -> None:
        self.url = url
        self.server = FakeServer()
        self.to_page: list[object] = []
        self.closed: list[tuple[int | None, str | None]] = []
        self.message: Callable[[object], Any] | None = None
        self.close_handler: Callable[..., Any] | None = None
        self.raise_on_send = False
        self.server_handle: Any = self.server

    def connect_to_server(self) -> Any:
        return self.server_handle

    def send(self, message: object) -> None:
        if self.raise_on_send:
            raise PlaywrightError("page send refused")
        self.to_page.append(message)

    async def close(self, code: int | None = None, reason: str | None = None) -> None:
        self.closed.append((code, reason))

    def on_message(self, handler: Callable[[object], Any]) -> None:
        self.message = handler

    def on_close(self, handler: Callable[..., Any]) -> None:
        self.close_handler = handler


class FakeContext:
    def __init__(self) -> None:
        self.handlers: list[tuple[str, Callable[[Any], Any]]] = []
        self.install_error: PlaywrightError | None = None

    async def route_web_socket(self, pattern: str, handler: Callable[[Any], Any]) -> None:
        if self.install_error is not None:
            raise self.install_error
        self.handlers.append((pattern, handler))


class RoutedPage(FakePage):
    """A fake page with a routable context and the emitter surface."""

    def __init__(self, *, context: FakeContext | None = None) -> None:
        super().__init__(url="https://app.test/")
        self.context = context if context is not None else FakeContext()
        self.listeners: dict[str, list[Callable[..., object]]] = {}

    def on(self, event: str, handler: Callable[..., object]) -> None:
        self.listeners.setdefault(event, []).append(handler)

    def remove_listener(self, event: str, handler: Callable[..., object]) -> None:
        handlers = self.listeners.get(event, [])
        if handler in handlers:
            handlers.remove(handler)

    def emit(self, event: str, *args: object) -> None:
        for handler in list(self.listeners.get(event, [])):
            handler(*args)

    def count(self, event: str) -> int:
        return len(self.listeners.get(event, []))


class Stack:
    def __init__(
        self,
        bridge: RouteWebSocketBridge,
        page: Any,
        session: Session,
        store: InMemoryStreamStore,
        service: StreamService,
        audit: AuditLog,
        registry: TransmitterRegistry,
    ) -> None:
        self.bridge = bridge
        self.page = page
        self.session = session
        self.store = store
        self.service = service
        self.audit = audit
        self.registry = registry

    @property
    def session_id(self) -> str:
        return self.session.session_id

    async def open(self, url: str = "wss://app.test/socket") -> FakeRoute:
        route = FakeRoute(url=url)
        handler = self.page.context.handlers[0][1]
        await handler(route)
        return route

    def connection_id(self) -> str:
        rows = self.store.list(self.session_id)
        assert len(rows) == 1
        return rows[0].connection_id

    def frames(self, *, limit: int | None = None) -> list[dict[str, object]]:
        connection_id = self.connection_id()
        page = self.service.frames(self.session_id, connection_id, limit=limit)
        return page["frames"]  # type: ignore[return-value]

    def audit_rows(self) -> list[dict[str, object]]:
        return [row for row in self.audit.tail(50) if row["tool"] == "page_ws"]


async def _stack(*, routed: bool = True) -> Stack:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    store = InMemoryStreamStore()
    recorder = InMemoryNetworkRecorder()
    events = EventService(clock)
    ingest = NetworkIngest(recorder, sessions, events, store)
    bridge = RouteWebSocketBridge(ingest, session)
    page = RoutedPage()
    if not routed:
        page.context = None  # type: ignore[assignment]
    await bridge.attach(page)
    registry = TransmitterRegistry()
    registry.bind(session.session_id, bridge)
    audit = AuditLog()
    service = StreamService(store, sessions, clock, audit=audit, transmitters=registry)
    return Stack(bridge, page, session, store, service, audit, registry)


# --------------------------------------------------------------------------- T-942
async def test_t942_transmit_forwards_the_exact_payload_and_records_once() -> None:
    stack = await _stack()
    route = await stack.open()

    text = await stack.service.send(stack.session_id, stack.connection_id(), text="ping")
    assert route.server.sent == ["ping"]
    assert text["transmitted"] is True
    assert text["delivery"] == "transmitted"
    assert text["transport"] == "browser_route"

    binary = (b"\x00\x01\xff",)
    encoded = "AAH/"
    sent = await stack.service.send(
        stack.session_id, stack.connection_id(), base64_value=encoded, opcode="binary"
    )
    assert route.server.sent[-1] == binary[0]
    assert sent["opcode"] == "binary"

    frames = stack.frames()
    assert [frame["direction"] for frame in frames] == ["sent", "sent"]
    assert [frame["bytes"] for frame in frames] == [4, 3]
    assert len(stack.audit_rows()) == 2


# --------------------------------------------------------------------------- T-943
async def test_t943_refused_transmit_is_named_and_records_no_frame() -> None:
    stack = await _stack()
    route = await stack.open()
    route.server.raise_on_send = True

    with pytest.raises(PageHandError) as refused:
        await stack.service.send(stack.session_id, stack.connection_id(), text="ping")
    assert refused.value.code is ErrorCode.NETWORK_STREAM_CLOSED
    assert refused.value.details["cause"] == "send_refused"
    assert stack.service.frames(stack.session_id, stack.connection_id())["count"] == 0
    assert stack.audit_rows() == []


# --------------------------------------------------------------------------- T-944
async def test_t944_without_a_routed_handle_the_write_fails_closed() -> None:
    stack = await _stack()
    await stack.open()

    with pytest.raises(PageHandError) as unknown:
        await stack.bridge.transmit(stack.session_id, "ws_missing", b"x", "text")
    assert unknown.value.code is ErrorCode.NETWORK_TRANSMIT_UNAVAILABLE
    assert stack.bridge.capabilities() == {
        "transport": "browser_route",
        "can_send": True,
        "can_close": True,
    }

    # An engine without ``route_web_socket`` observes only, and says so.
    observed = await _stack(routed=False)
    observed.page.emit("websocket", _ObservedSocket())
    connection_id = observed.connection_id()
    assert observed.bridge.capabilities() == {
        "transport": "observe",
        "can_send": False,
        "can_close": False,
    }
    with pytest.raises(PageHandError) as unavailable:
        await observed.service.send(observed.session_id, connection_id, text="ping")
    assert unavailable.value.code is ErrorCode.NETWORK_TRANSMIT_UNAVAILABLE
    assert observed.service.frames(observed.session_id, connection_id)["count"] == 0
    assert observed.audit_rows() == []


class _ObservedSocket:
    def __init__(self) -> None:
        self.url = "wss://app.test/observed"
        self.listeners: dict[str, list[Callable[..., object]]] = {}

    def on(self, event: str, handler: Callable[..., object]) -> None:
        self.listeners.setdefault(event, []).append(handler)

    def remove_listener(self, event: str, handler: Callable[..., object]) -> None:
        handlers = self.listeners.get(event, [])
        if handler in handlers:
            handlers.remove(handler)


# --------------------------------------------------------------------------- T-945
async def test_t945_close_is_accepted_only_when_the_wire_accepts_it() -> None:
    stack = await _stack()
    route = await stack.open()

    closed = await stack.service.close(
        stack.session_id, stack.connection_id(), code=1_000, reason="bye"
    )
    assert route.server.closed == [(1_000, "bye")]
    assert route.closed == [(1_000, "bye")]
    assert closed["socket_closed"] is True
    assert closed["delivery"] == "socket_closed"
    assert len(stack.audit_rows()) == 1

    refused = await _stack()
    refused_route = await refused.open()
    refused_route.server.raise_on_close = True
    result = await refused.service.close(
        refused.session_id, refused.connection_id(), code=1_000, reason="bye"
    )
    assert result["socket_closed"] is False
    assert result["delivery"] == "socket_already_closed"
    assert refused_route.closed == []
    connection = refused.store.get(refused.session_id, refused.connection_id())
    assert connection.closed is True
    assert len(refused.audit_rows()) == 1


# --------------------------------------------------------------------------- T-946
async def test_t946_wire_close_tombstones_once_and_a_late_send_is_refused() -> None:
    stack = await _stack()
    route = await stack.open()
    connection_id = stack.connection_id()

    # Playwright 1.61 cannot surface a close callback without breaking its own
    # context teardown, so the wire is probed by the next write (ADR 0067).
    route.server.raise_on_send = True
    with pytest.raises(PageHandError) as wire_closed:
        await stack.bridge.transmit(stack.session_id, connection_id, b"x", "text")
    assert wire_closed.value.code is ErrorCode.NETWORK_STREAM_CLOSED
    assert wire_closed.value.details["cause"] == "send_refused"
    connection = stack.store.get(stack.session_id, connection_id)
    assert connection.closed is True and connection.close_reason == "wire_closed"
    assert len(stack.audit_rows()) == 0

    # The tombstone is terminal: a repeat is named, and it closes only once.
    with pytest.raises(PageHandError) as repeat:
        await stack.service.send(stack.session_id, connection_id, text="again")
    assert repeat.value.code is ErrorCode.NETWORK_STREAM_CLOSED
    assert stack.store.get(stack.session_id, connection_id).closed is True

    with pytest.raises(PageHandError) as late:
        await stack.bridge.transmit(stack.session_id, connection_id, b"x", "text")
    assert late.value.code is ErrorCode.NETWORK_STREAM_CLOSED
    assert late.value.details["cause"] == "wire_closed"

    already = await stack.bridge.close(stack.session_id, connection_id, 1_000, "bye")
    assert already.accepted is False and already.wire_closed is True


# --------------------------------------------------------------------------- T-947
async def test_t947_thousand_page_frames_forward_and_record_in_order() -> None:
    stack = await _stack()
    route = await stack.open()

    for index in range(1_000):
        assert route.message is not None
        route.message(f"message-{index}")
    assert route.server.sent == [f"message-{index}" for index in range(1_000)]

    frames = stack.frames(limit=1_000)
    assert len(frames) == 1_000
    assert [frame["seq"] for frame in frames] == list(range(1, 1_001))
    assert [frame["direction"] for frame in frames] == ["sent"] * 1_000
    assert frames[999]["payload"] == "message-999"
    assert stack.bridge.failures == 0


# --------------------------------------------------------------------------- T-948
async def test_t948_one_wire_frame_is_recorded_exactly_once() -> None:
    stack = await _stack()
    route = await stack.open()
    connection_id = stack.connection_id()

    assert route.message is not None
    route.message("from-page")
    assert route.server.message is not None
    route.server.message(b"from-server")
    await stack.service.send(stack.session_id, connection_id, text="from-agent")

    assert route.server.sent == ["from-page", "from-agent"]
    assert route.to_page == [b"from-server"]
    frames = stack.frames()
    assert [(frame["direction"], frame["bytes"]) for frame in frames] == [
        ("sent", 9),
        ("received", 11),
        ("sent", 10),
    ]
    assert frames[1]["payload_encoding"] == "base64"


# --------------------------------------------------------------------------- T-949
async def test_t949_refused_forward_records_nothing_and_counts_one_failure() -> None:
    stack = await _stack()
    route = await stack.open()
    route.server.raise_on_send = True

    assert route.message is not None
    route.message("swallowed")
    assert stack.bridge.failures == 1
    assert stack.service.frames(stack.session_id, stack.connection_id())["count"] == 0

    route.server.raise_on_send = False
    route.raise_on_send = True
    assert route.server.message is not None
    route.server.message("not-delivered")
    assert stack.bridge.failures == 2
    assert stack.service.frames(stack.session_id, stack.connection_id())["count"] == 0


# --------------------------------------------------------------------------- T-950
async def test_t950_late_callbacks_after_teardown_are_dropped_not_recorded() -> None:
    stack = await _stack()
    route = await stack.open()
    connection_id = stack.connection_id()
    stack.bridge.shutdown()

    assert route.message is not None
    route.message("late")
    assert route.server.message is not None
    route.server.message("late-server")
    assert stack.bridge.dropped >= 2
    assert stack.service.frames(stack.session_id, connection_id)["count"] == 0

    with pytest.raises(PageHandError) as gone:
        await stack.bridge.transmit(stack.session_id, connection_id, b"x", "text")
    assert gone.value.code is ErrorCode.NETWORK_TRANSMIT_UNAVAILABLE


async def test_install_failure_falls_back_to_observe_and_keeps_the_page_listener() -> None:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    store = InMemoryStreamStore()
    ingest = NetworkIngest(InMemoryNetworkRecorder(), sessions, EventService(clock), store)
    context = FakeContext()
    context.install_error = PlaywrightError("route unsupported")
    page = RoutedPage(context=context)
    bridge = RouteWebSocketBridge(ingest, session)

    await bridge.attach(page)

    assert bridge.routed is False
    assert page.count("websocket") == 1
    assert bridge.capabilities()["transport"] == "observe"


# ------------------------------------------------------- port/registry surface
async def test_registry_binds_resolves_capabilities_and_releases() -> None:
    registry = TransmitterRegistry()
    assert registry.lookup("s_1") is None
    assert registry.capabilities("s_1") == {
        "transport": "observe",
        "can_send": False,
        "can_close": False,
    }
    with pytest.raises(PageHandError) as missing:
        registry.require("s_1")
    assert missing.value.code is ErrorCode.NETWORK_TRANSMIT_UNAVAILABLE
    assert missing.value.details["reason"] == "no_transmitter"

    transmitter = FakeTransmitter()
    registry.bind("s_1", transmitter)
    assert registry.lookup("s_1") is transmitter
    assert registry.capabilities("s_1")["can_send"] is True
    registry.release("s_1")
    assert registry.lookup("s_1") is None


async def test_service_without_a_registry_fails_closed_before_any_frame() -> None:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    store = InMemoryStreamStore()
    store.open(session.session_id, "ws_1", tab_id=session.tab_id, kind="ws", url="", opened_ms=1)
    service = StreamService(store, sessions, clock)

    with pytest.raises(PageHandError) as unavailable:
        await service.send(session.session_id, "ws_1", text="x")
    assert unavailable.value.code is ErrorCode.NETWORK_TRANSMIT_UNAVAILABLE
    assert store.frames(session.session_id, "ws_1").frames == ()


async def test_text_frames_must_be_utf8() -> None:
    stack = await _stack()
    await stack.open()
    with pytest.raises(PageHandError) as invalid:
        await stack.service.send(
            stack.session_id, stack.connection_id(), base64_value="/w==", opcode="text"
        )
    assert invalid.value.code is ErrorCode.SCHEMA_INVALID
    assert stack.service.frames(stack.session_id, stack.connection_id())["count"] == 0


# ------------------------------------------------------------- bridge corners
async def test_attach_is_idempotent_and_unbind_stops_production() -> None:
    stack = await _stack()
    await stack.bridge.attach(stack.page)
    assert len(stack.page.context.handlers) == 1  # second attach is a no-op
    stack.bridge.unbind()
    stack.bridge.unbind()
    stack.bridge.shutdown()
    route = FakeRoute()
    await stack.page.context.handlers[0][1](route)
    assert route.closed == [(None, "")]
    assert stack.store.list(stack.session_id) == ()


async def test_a_route_without_a_server_handle_stays_observable_but_unwritable() -> None:
    stack = await _stack()
    route = FakeRoute()
    route.server_handle = None

    class NoConnect(FakeRoute):
        connect_to_server = None  # type: ignore[assignment]

    no_connect = NoConnect()
    await stack.page.context.handlers[0][1](no_connect)
    connection_id = stack.connection_id()
    with pytest.raises(PageHandError) as unavailable:
        await stack.bridge.transmit(stack.session_id, connection_id, b"x", "binary")
    assert unavailable.value.code is ErrorCode.NETWORK_TRANSMIT_UNAVAILABLE

    raising = FakeRoute()

    def explode() -> Any:
        raise PlaywrightError("already connected")

    raising.connect_to_server = explode  # type: ignore[method-assign]
    await stack.page.context.handlers[0][1](raising)
    assert stack.bridge.failures >= 1
    assert stack.store.list(stack.session_id)[-1].closed is False


async def test_sink_open_failure_and_a_repeated_close_are_counted() -> None:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")

    class BrokenOpen(InMemoryStreamStore):
        def open(self, *args: object, **kwargs: object) -> Any:
            raise PageHandError(ErrorCode.NETWORK_STREAM_CLOSED, "already closed")

    broken = BrokenOpen()
    ingest = NetworkIngest(InMemoryNetworkRecorder(), sessions, EventService(clock), broken)
    bridge = RouteWebSocketBridge(ingest, session)
    page = RoutedPage()
    await bridge.attach(page)
    await page.context.handlers[0][1](FakeRoute())
    assert bridge.dropped >= 1

    store = InMemoryStreamStore()
    good = NetworkIngest(InMemoryNetworkRecorder(), sessions, EventService(clock), store)
    sink_bridge = RouteWebSocketBridge(good, session)
    connection_id = sink_bridge._sink.next_id()  # noqa: SLF001
    sink_bridge._sink.open(connection_id, "wss://app.test/socket")  # noqa: SLF001
    sink_bridge._sink.close(connection_id, "remote_close")  # noqa: SLF001
    dropped = sink_bridge._sink.dropped  # noqa: SLF001
    sink_bridge._sink.close(connection_id, "remote_close")  # noqa: SLF001
    assert sink_bridge._sink.dropped == dropped + 1  # late callback counted once
    store.release(session.session_id)
    sink_bridge._sink.close(connection_id, "remote_close")  # noqa: SLF001
    assert sink_bridge._sink.dropped == dropped + 2
    sink_bridge._sink.note_error(  # noqa: SLF001
        PageHandError(ErrorCode.SCHEMA_INVALID, "unexpected")
    )
    assert sink_bridge._sink.failures == 1  # noqa: SLF001


async def test_forward_and_close_require_callable_handles() -> None:
    stack = await _stack()
    route = await stack.open()
    connection_id = stack.connection_id()

    class Bare:
        pass

    assert stack.bridge._wire.forward(Bare(), "x") is False  # noqa: SLF001
    assert await stack.bridge._wire.close_peer(Bare(), 1_000, "x") is False  # noqa: SLF001
    assert stack.bridge.failures >= 1

    stack.bridge._wire.mark_wire_closed(connection_id)  # noqa: SLF001
    closed = await stack.bridge.close(stack.session_id, connection_id, 1_000, "bye")
    assert closed.accepted is False and closed.wire_closed is True
    assert route.server.closed == []


async def test_a_route_that_cannot_subscribe_is_counted_not_registered() -> None:
    stack = await _stack()

    class Unsubscribable(FakeRoute):
        def on_message(self, handler: Callable[[object], Any]) -> None:
            raise PlaywrightError("subscription refused")

    await stack.page.context.handlers[0][1](Unsubscribable())

    assert stack.bridge.failures >= 1
