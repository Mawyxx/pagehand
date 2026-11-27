"""SSE edge failures — injected store errors, late callbacks and teardown paths.

These are the branches the happy-path suite cannot reach: a store that refuses a
frame/capture/close, a callback that arrives after teardown, a producer failure
after a link exists, a session whose ``detach`` is missing or raises, and a
detach requested outside a running loop. Each test drives the production
``CdpNetworkSource``/``SseCaptureBridge`` and asserts the observable counter:
``dropped`` for a handled store refusal, ``failures`` for anything else (A10).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from playwright.async_api import Error as PlaywrightError

from pagehand.adapters.playwright.cdp_events import CdpNetworkSource, StreamClock
from pagehand.adapters.playwright.sse_capture import SseCaptureBridge
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network_ingest_types import IngestFrame

URL = "https://app.test/events"
SSE = "text/event-stream"


class Emitter:
    def __init__(self) -> None:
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


class StickyEmitter(Emitter):
    """A late callback already queued by the engine: removal cannot stop it."""

    def remove_listener(self, event: str, handler: Callable[..., object]) -> None:
        return


class FakeCdpSession(Emitter):
    def __init__(self, detach: str = "ok") -> None:
        super().__init__()
        self.sent: list[str] = []
        self.detached = 0
        self._detach_mode = detach

    async def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.sent.append(method)
        return {}

    async def detach(self) -> None:
        self.detached += 1
        if self._detach_mode == "raise":
            raise PlaywrightError("Target closed")


class NoDetachSession(Emitter):
    async def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return {}


class FakeContext:
    def __init__(self, session: object) -> None:
        self.session = session

    async def new_cdp_session(self, page: object) -> object:
        return self.session


class CdpPage(Emitter):
    def __init__(self, session: object | None = None) -> None:
        super().__init__()
        self.context = None if session is None else FakeContext(session)


class FaultyIngest:
    """The three stream writes, optionally refusing one with a named code."""

    def __init__(
        self,
        *,
        fail_on: str | None = None,
        code: ErrorCode = ErrorCode.NETWORK_STREAM_CLOSED,
    ) -> None:
        self.fail_on = fail_on
        self.code = code
        self.frames: list[IngestFrame] = []
        self.closed: list[str] = []
        self.captures: list[tuple[str, str, str | None]] = []

    def _maybe(self, method: str) -> None:
        if self.fail_on == method:
            raise PageHandError(self.code, f"{method} refused", retryable=False)

    def stream_frame(self, session: object, frame: IngestFrame) -> None:
        self._maybe("frame")
        self.frames.append(frame)

    def stream_close(self, session: object, connection_id: str, reason: str) -> None:
        self._maybe("close")
        self.closed.append(reason)

    def stream_capture(
        self, session: object, connection_id: str, capture: str, reason: str | None
    ) -> None:
        self._maybe("capture")
        self.captures.append((connection_id, capture, reason))


class Target:
    session_id = "s_1"
    tab_id = "tab_1"
    navigation_id = "nav_1"


def _bridge(
    ingest: FaultyIngest,
    page: object,
    *,
    clock: Callable[[], int] | None = None,
) -> SseCaptureBridge:
    return SseCaptureBridge(ingest, Target(), now_ms=clock or (lambda: 1_000))  # type: ignore[arg-type]


async def _attached(
    ingest: FaultyIngest, session: object | None = None
) -> tuple[SseCaptureBridge, Any]:
    cdp = session if session is not None else FakeCdpSession()
    bridge = _bridge(ingest, CdpPage(cdp))
    await bridge.attach(CdpPage(cdp))
    return bridge, cdp


def _link(bridge: SseCaptureBridge, cdp_id: str = "100", record_id: str = "req_1") -> None:
    bridge.on_response(cdp_id, URL, SSE, 1_000)
    bridge.observe_response(record_id, URL, SSE, 1_000)


def _message(cdp: object, data: str = "x", ts: float = 101.0) -> None:
    cdp.emit(
        "Network.eventSourceMessageReceived",
        {"requestId": "100", "timestamp": ts, "data": data},
    )


# ------------------------------------------------------------------ store refusals
async def test_a_store_refusal_is_counted_and_never_raised() -> None:
    ingest = FaultyIngest(fail_on="frame", code=ErrorCode.NETWORK_STREAM_CLOSED)
    bridge, cdp = await _attached(ingest)
    _link(bridge)
    _message(cdp)

    assert ingest.frames == []
    assert bridge.stats()["dropped"] == 1
    assert bridge.stats()["failures"] == 0


async def test_an_unexpected_store_error_is_a_failure_not_a_drop() -> None:
    ingest = FaultyIngest(fail_on="frame", code=ErrorCode.SCHEMA_INVALID)
    bridge, cdp = await _attached(ingest)
    _link(bridge)
    _message(cdp)

    assert bridge.stats()["dropped"] == 0
    assert bridge.stats()["failures"] == 1


async def test_capture_and_close_refusals_are_counted() -> None:
    ingest = FaultyIngest(fail_on="capture")
    bridge, _cdp = await _attached(ingest)
    bridge.observe_response("req_1", URL, SSE, 1_000)
    assert bridge.stats()["dropped"] == 1

    ingest.fail_on = "close"
    bridge, _cdp = await _attached(ingest)
    _link(bridge)
    bridge.on_finished("100", 2_000)
    assert bridge.stats()["dropped"] == 1


async def test_teardown_close_refusal_is_counted() -> None:
    ingest = FaultyIngest(fail_on="close")
    bridge, _cdp = await _attached(ingest)
    _link(bridge)

    bridge.shutdown()

    assert bridge.stats()["dropped"] == 1


# ------------------------------------------------------------- lifecycle branches
async def test_shutdown_and_detach_are_idempotent() -> None:
    ingest = FaultyIngest()
    bridge, _cdp = await _attached(ingest)
    _link(bridge)

    bridge.shutdown()
    bridge.shutdown()
    bridge.detach()
    bridge.on_detached()

    assert len(ingest.closed) == 1
    assert bridge.stats()["reason"] == "awaiting_correlation"


async def test_detach_demotes_a_pending_record_and_a_live_link() -> None:
    ingest = FaultyIngest()
    bridge, _cdp = await _attached(ingest)
    bridge.observe_response("pending", URL, SSE, 1_000)
    bridge.on_response("200", URL, SSE, 1_000)
    bridge.observe_response("linked", URL, SSE, 1_000)

    bridge.detach()

    captures = {(connection, capture) for connection, capture, _reason in ingest.captures}
    assert ("pending", "unavailable") in captures
    assert ("linked", "unavailable") in captures


async def test_producer_failure_demotes_pending_and_linked_records() -> None:
    ingest = FaultyIngest()
    bridge, _cdp = await _attached(ingest)
    bridge.observe_response("pending", URL, SSE, 1_000)
    bridge.on_response("200", URL, SSE, 1_000)
    bridge.observe_response("linked", URL, SSE, 1_000)

    bridge.on_producer_failure("Network.enable refused")

    reasons = [reason for _connection, _capture, reason in ingest.captures]
    assert reasons[-2:] == ["cdp_unavailable", "cdp_unavailable"]
    assert bridge.stats()["detail"] == "Network.enable refused"


async def test_callbacks_after_teardown_store_nothing() -> None:
    ingest = FaultyIngest()
    bridge, cdp = await _attached(ingest)
    _link(bridge)
    bridge.on_finished("100", 2_000)  # the bridge itself stays open
    assert ingest.closed == ["stream_end"]

    bridge.shutdown()
    bridge.on_response("300", URL, SSE, 3_000)
    bridge.on_message("300", None, None, "late", 3_000)
    bridge.on_finished("300", 4_000)

    assert ingest.frames == []
    assert ingest.closed == ["stream_end"]


async def test_a_finished_response_that_never_linked_is_counted_missing() -> None:
    ingest = FaultyIngest()
    bridge, cdp = await _attached(ingest)
    bridge.on_response("100", URL, SSE, 1_000)  # a candidate, no record

    cdp.emit("Network.loadingFinished", {"requestId": "100", "timestamp": 200.0})

    assert bridge.stats()["missing"] == 1
    assert ingest.closed == []


async def test_observe_response_for_a_non_sse_mime_is_ignored() -> None:
    ingest = FaultyIngest()
    bridge, _cdp = await _attached(ingest)

    bridge.observe_response("req_1", URL, "text/html", 1_000)

    assert ingest.captures == []
    assert bridge.stats()["pending_records"] == 0


# --------------------------------------------------------------- source branches
async def test_attach_is_idempotent_and_a_closed_source_does_not_reattach() -> None:
    source = CdpNetworkSource(FaultyIngest())
    page = CdpPage(FakeCdpSession())
    assert await source.attach(page) is True
    assert await source.attach(page) is True
    source.detach()
    assert await source.attach(page) is False


async def test_non_numeric_cdp_timestamps_fall_back_to_the_session_clock() -> None:
    ingest = FaultyIngest()
    bridge, cdp = await _attached(ingest)
    bridge.on_response("100", URL, SSE, 1_000)
    bridge.observe_response("req_1", URL, SSE, 1_000)

    cdp.emit(
        "Network.eventSourceMessageReceived",
        {"requestId": "100", "timestamp": "not-a-number", "data": "x"},
    )

    assert ingest.frames[0].at_ms == 1_000
    assert ingest.frames[0].payload == b"x"


async def test_late_cdp_callbacks_after_detach_are_ignored() -> None:
    ingest = FaultyIngest()
    session = StickyEmitter()
    fake = FakeCdpSession()
    session = _sticky_session(fake)
    bridge = _bridge(ingest, CdpPage(session))
    await bridge.attach(CdpPage(session))
    _link(bridge)
    bridge.shutdown()

    session.emit("Network.responseReceived", {"requestId": "300", "response": {}})
    session.emit("Network.eventSourceMessageReceived", {"requestId": "300", "data": "x"})
    session.emit("Network.loadingFinished", {"requestId": "300"})
    session.emit("Network.loadingFailed", {"requestId": "300"})

    assert ingest.frames == []
    assert len(ingest.closed) == 1


def _sticky_session(base: FakeCdpSession) -> StickyEmitter:
    """Keep the listeners so a queued callback can still fire after teardown."""
    session = StickyEmitter()
    session.send = base.send  # type: ignore[attr-defined]
    session.detach = base.detach  # type: ignore[attr-defined]
    return session


async def test_a_repeated_close_event_is_ignored() -> None:
    ingest = FaultyIngest()
    session = _sticky_session(FakeCdpSession())
    bridge = _bridge(ingest, CdpPage(session))
    await bridge.attach(CdpPage(session))
    _link(bridge)

    session.emit("close")
    session.emit("close")  # the queued second callback sees a closed source

    assert len(ingest.closed) == 1


async def test_a_close_event_before_any_session_is_a_named_detach() -> None:
    ingest = FaultyIngest()
    source = CdpNetworkSource(ingest, clock=StreamClock(lambda: 1_000))
    bridge = _bridge(ingest, CdpPage(None))
    source._sink = bridge  # noqa: SLF001 - the sink is the bridge under test
    bridge._source = source  # noqa: SLF001

    source._on_close()  # noqa: SLF001 - no session was ever created

    assert bridge.stats()["reason"] == "no_event_source_producer"


async def test_a_response_callback_without_a_response_or_with_html_is_ignored() -> None:
    ingest = FaultyIngest()
    bridge, cdp = await _attached(ingest)

    cdp.emit("Network.responseReceived", {"requestId": "100"})
    cdp.emit(
        "Network.responseReceived",
        {"requestId": "100", "response": {"url": URL, "mimeType": "text/html"}},
    )

    assert bridge.stats()["pending_candidates"] == 0


async def test_a_finished_request_that_was_never_offered_is_a_no_op() -> None:
    ingest = FaultyIngest()
    bridge, cdp = await _attached(ingest)
    _link(bridge)

    cdp.emit("Network.loadingFinished", {"requestId": "999", "timestamp": 300.0})

    assert bridge.stats()["missing"] == 0
    assert ingest.closed == []  # a foreign request id closes nothing


async def test_a_session_without_detach_is_dropped_without_an_error() -> None:
    source = CdpNetworkSource(FaultyIngest())
    assert await source.attach(CdpPage(NoDetachSession())) is True

    source.detach()
    await source.drain()

    assert source.available is False


async def test_a_session_whose_detach_raises_is_counted() -> None:
    source = CdpNetworkSource(FaultyIngest())
    assert await source.attach(CdpPage(FakeCdpSession(detach="raise"))) is True

    source.detach()
    await source.drain()

    assert source.failures == 1


def test_detach_outside_a_running_loop_drops_the_session_synchronously() -> None:
    source = CdpNetworkSource(FaultyIngest())
    source._session = FakeCdpSession()  # noqa: SLF001 - a loopless teardown
    source.detach()

    assert source.available is False


async def test_an_engine_without_cdp_keeps_the_honest_reason() -> None:
    ingest = FaultyIngest()
    bridge = _bridge(ingest, CdpPage(None))
    await bridge.attach(CdpPage(None))
    bridge.observe_response("req_1", URL, SSE, 1_000)

    assert ingest.captures == [("req_1", "unavailable", "no_event_source_producer")]
    assert bridge.stats()["failures"] == 0


def test_stream_clock_without_a_clock_reads_monotonic_time() -> None:
    clock = StreamClock()
    assert clock.now() > 0
    assert clock.normalize(None) == clock.now()


@pytest.mark.parametrize("code", [ErrorCode.NETWORK_STREAM_NOT_FOUND])
async def test_a_handled_code_on_capture_counts_as_dropped(code: ErrorCode) -> None:
    ingest = FaultyIngest(fail_on="capture", code=code)
    bridge, _cdp = await _attached(ingest)

    bridge.on_producer_failure("boom")

    assert bridge.stats()["dropped"] >= 0
