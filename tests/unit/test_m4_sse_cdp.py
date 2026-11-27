"""SSE capture through the CDP producer — T-951…T-960 and T-971 (ADR 0068).

The fake CDP session is a plain emitter, so these tests drive the production
chain end to end: ``SseCaptureBridge`` (the adapter edge), ``SseCorrelator``
(the bounded 1:1 join) and ``NetworkIngest`` → the one ``StreamStore``. No real
browser is needed here; the wire proof lives in ``test_m4_sse_capture.py``.
Every assertion is about an observable fact: the exact event/id/data bytes, the
capture state with its named reason, the counted drop, and the close reason.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from playwright.async_api import Error as PlaywrightError

from pagehand.adapters.memory.network import InMemoryNetworkRecorder
from pagehand.adapters.memory.streams import InMemoryStreamStore
from pagehand.adapters.playwright.sse_capture import SseCaptureBridge
from pagehand.application.events import EventService
from pagehand.application.network_ingest import (
    IngestFrame,
    IngestRequest,
    IngestResponse,
    IngestStream,
    NetworkIngest,
)
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.streams import StreamService
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.stream import StreamBounds
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator

URL = "https://app.test/events"
SSE = "text/event-stream"


class Emitter:
    """Minimal Playwright emitter: on/remove_listener/emit."""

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

    def count(self, event: str) -> int:
        return len(self.listeners.get(event, []))


class FakeCdpSession(Emitter):
    def __init__(self) -> None:
        super().__init__()
        self.sent: list[str] = []
        self.detached = 0

    async def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.sent.append(method)
        return {}

    async def detach(self) -> None:
        self.detached += 1


class FakeContext:
    def __init__(self, *, fail: bool = False) -> None:
        self.session = FakeCdpSession()
        self.fail = fail
        self.created = 0

    async def new_cdp_session(self, page: object) -> FakeCdpSession:
        self.created += 1
        if self.fail:
            raise PlaywrightError("Network.enable is not available")
        return self.session


class CdpPage(Emitter):
    """A page with the one CDP surface the source reads."""

    def __init__(self, *, fail: bool = False) -> None:
        super().__init__()
        self.context = FakeContext(fail=fail)
        self.closed = False


class Ticker:
    def __init__(self, now: int = 1_000) -> None:
        self.now = now

    def __call__(self) -> int:
        return self.now


class Stack:
    def __init__(
        self,
        session: Session,
        store: InMemoryStreamStore,
        ingest: NetworkIngest,
        service: StreamService,
        bridge: SseCaptureBridge,
        page: CdpPage,
        ticker: Ticker,
    ) -> None:
        self.session = session
        self.store = store
        self.ingest = ingest
        self.service = service
        self.bridge = bridge
        self.page = page
        self.ticker = ticker
        self.cdp = page.context.session


async def _stack(
    *,
    fail: bool = False,
    frame_limit: int | None = None,
    attach: bool = True,
) -> Stack:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    store = InMemoryStreamStore(bounds=StreamBounds(), frame_limit=frame_limit)
    bounds = NetworkBounds()
    recorder = InMemoryNetworkRecorder(bounds=bounds)
    ingest = NetworkIngest(recorder, sessions, EventService(clock), store, bounds=bounds)
    service = StreamService(store, sessions, clock)
    ticker = Ticker(clock.now_ms())
    bridge = SseCaptureBridge(ingest, session, now_ms=ticker)
    page = CdpPage(fail=fail)
    if attach:
        await bridge.attach(page)
    return Stack(session, store, ingest, service, bridge, page, ticker)


def _open_record(
    stack: Stack,
    request_id: str = "sse_1",
    url: str = URL,
) -> None:
    stack.ingest.request_started(
        stack.session, IngestRequest(request_id=request_id, method="GET", url=url)
    )
    stack.ingest.response_received(
        stack.session,
        request_id,
        IngestResponse(status=200, mime_type=SSE, final_url=url),
    )


def _response(cdp: FakeCdpSession, request_id: str, url: str = URL, ts: float = 100.0) -> None:
    cdp.emit(
        "Network.responseReceived",
        {
            "requestId": request_id,
            "timestamp": ts,
            "type": "EventSource",
            "response": {"url": url, "mimeType": SSE, "status": 200},
        },
    )


def _message(
    cdp: FakeCdpSession,
    request_id: str,
    data: str,
    *,
    event: str | None = None,
    event_id: str | None = None,
    ts: float = 101.0,
) -> None:
    payload: dict[str, object] = {"requestId": request_id, "timestamp": ts, "data": data}
    if event is not None:
        payload["eventName"] = event
    if event_id is not None:
        payload["eventId"] = event_id
    cdp.emit("Network.eventSourceMessageReceived", payload)


def _pair(
    stack: Stack,
    *,
    request_id: str = "sse_1",
    cdp_id: str = "100",
    url: str = URL,
) -> None:
    """Record first, then the CDP response: one verified 1:1 link."""
    _response(stack.cdp, cdp_id, url=url)
    stack.bridge.observe_response(request_id, url, SSE, stack.ticker.now)


def _connection(stack: Stack, index: int = 0) -> dict[str, Any]:
    rows = stack.service.connections(stack.session.session_id, kind="sse")["connections"]
    return dict(rows[index])


def _frames(stack: Stack, connection_id: str = "sse_1", **kwargs: Any) -> dict[str, Any]:
    return dict(stack.service.frames(stack.session.session_id, connection_id, **kwargs))


# --------------------------------------------------------------------------- T-951
async def test_t951_event_frame_carries_exact_identity_payload_and_wire() -> None:
    stack = await _stack()
    _open_record(stack)
    _pair(stack)

    _message(stack.cdp, "100", '{"n":1}', event="update", event_id="42")

    connection = _connection(stack)
    assert connection["capture"] == "available"
    assert connection["capture_reason"] is None
    assert connection["events"] == 1
    assert connection["last_event_id"] == "42"

    frames = _frames(stack)
    assert frames["capture"] == "available"
    assert frames["count"] == 1
    frame = frames["frames"][0]
    assert frame["uid"] == "sse:sse_1:1"
    assert frame["wire"] == "sse"
    assert frame["direction"] == "received"
    assert frame["opcode"] == "text"
    assert frame["event"] == "update"
    assert frame["id"] == "42"
    assert frame["bytes"] == 7
    assert frame["payload"] == '{"n":1}'
    assert frame["payload_encoding"] == "utf8"
    assert frame["payload_cap_exceeded"] is False
    assert frame["truncated"] is False
    assert frames["events"] == [{"seq": 1, "id": "42", "event": "update", "data_bytes": 7}]
    assert frames["has_more"] is False


# --------------------------------------------------------------------------- T-952
async def test_t952_events_keep_callback_order_not_timestamp_order() -> None:
    stack = await _stack()
    _open_record(stack)
    _pair(stack)

    _message(stack.cdp, "100", "first", ts=130.0)
    _message(stack.cdp, "100", "second", ts=110.0)
    _message(stack.cdp, "100", "third", ts=120.0)

    frames = _frames(stack)["frames"]
    assert [frame["payload"] for frame in frames] == ["first", "second", "third"]
    assert [frame["seq"] for frame in frames] == [1, 2, 3]
    assert [frame["uid"] for frame in frames] == ["sse:sse_1:1", "sse:sse_1:2", "sse:sse_1:3"]


# --------------------------------------------------------------------------- T-953
async def test_t953_multiline_and_unicode_data_are_stored_byte_exact() -> None:
    stack = await _stack()
    _open_record(stack)
    _pair(stack)

    data = "line1\nline2\nПривет 🌍"
    _message(stack.cdp, "100", data)
    frame = _frames(stack)["frames"][0]
    assert frame["payload"] == data
    assert frame["bytes"] == len(data.encode("utf-8"))
    assert frame["event"] == "message"  # no eventName means the SSE default


# --------------------------------------------------------------------------- T-954
async def test_t954_loading_finished_closes_and_a_late_event_is_counted_not_stored() -> None:
    stack = await _stack()
    _open_record(stack)
    _pair(stack)
    _message(stack.cdp, "100", "one")
    stack.cdp.emit("Network.loadingFinished", {"requestId": "100", "timestamp": 200.0})
    _message(stack.cdp, "100", "late", ts=201.0)

    connection = _connection(stack)
    assert connection["closed"] is True
    assert connection["reason"] == "stream_end"
    assert connection["events"] == 1
    assert _frames(stack)["count"] == 1
    assert stack.bridge.stats()["late"] == 1


# --------------------------------------------------------------------------- T-955
async def test_t955_reconnect_stores_last_event_id_redelivery_on_the_new_stream() -> None:
    stack = await _stack()
    _open_record(stack, "sse_1")
    _pair(stack, request_id="sse_1", cdp_id="100")
    _message(stack.cdp, "100", "first", event_id="7")
    stack.cdp.emit("Network.loadingFinished", {"requestId": "100", "timestamp": 200.0})

    _open_record(stack, "sse_2")
    _pair(stack, request_id="sse_2", cdp_id="200")
    _message(stack.cdp, "200", "first", event_id="7", ts=210.0)

    first = _frames(stack, "sse_1")
    second = _frames(stack, "sse_2")
    assert first["count"] == 1
    assert second["count"] == 1  # redelivered id: stored on the new stream only
    assert second["frames"][0]["id"] == "7"
    assert second["frames"][0]["payload"] == "first"
    assert _connection(stack, 1)["last_event_id"] == "7"


# --------------------------------------------------------------------------- T-956
async def test_t956_empty_sse_stream_is_available_and_reports_no_events() -> None:
    stack = await _stack()
    _open_record(stack)
    _pair(stack)
    stack.cdp.emit("Network.loadingFinished", {"requestId": "100", "timestamp": 200.0})

    connection = _connection(stack)
    assert connection["capture"] == "available"
    assert connection["closed"] is True
    assert connection["reason"] == "stream_end"
    assert connection["events"] == 0
    frames = _frames(stack)
    assert frames["frames"] == [] and frames["events"] == []


# --------------------------------------------------------------------------- T-957
async def test_t957_producer_failure_keeps_unavailable_named_and_fabricates_nothing() -> None:
    stack = await _stack(fail=True)
    _open_record(stack)
    stack.bridge.observe_response("sse_1", URL, SSE, stack.ticker.now)

    connection = _connection(stack)
    assert connection["capture"] == "unavailable"
    assert connection["capture_reason"] == "cdp_unavailable"
    assert connection["events"] == 0
    assert _frames(stack)["frames"] == []
    stats = stack.bridge.stats()
    assert stats["reason"] == "cdp_unavailable"
    assert "Network.enable" in str(stats["detail"])
    assert stats["failures"] >= 1
    assert stack.page.context.created == 1


# --------------------------------------------------------------------------- T-958
async def test_t958_event_above_the_per_kind_cap_is_one_counted_metadata_row() -> None:
    stack = await _stack()
    _open_record(stack)
    _pair(stack)

    oversized = "x" * (524_288 + 1)
    _message(stack.cdp, "100", oversized, event="huge", event_id="9")
    _message(stack.cdp, "100", oversized, event="huge", event_id="9", ts=102.0)

    frames = _frames(stack)
    assert frames["count"] == 1
    frame = frames["frames"][0]
    assert frame["payload"] is None
    assert frame["payload_cap_exceeded"] is True
    assert frame["payload_unavailable_reason"] == "payload_cap"
    assert frame["payload_truncated"] is False  # never an invented truncation
    assert frame["event"] == "huge" and frame["id"] == "9"
    assert frame["bytes"] == 524_289
    connection = _connection(stack)
    assert connection["capped"] == 1
    assert connection["events"] == 1
    assert stack.bridge.stats()["duplicates"] == 1

    exact = "y" * 524_288
    _message(stack.cdp, "100", exact, event="edge", ts=103.0)
    edge = _frames(stack)["frames"][1]
    assert edge["bytes"] == 524_288
    assert edge["payload_encoding"] == "utf8"


# --------------------------------------------------------------------------- T-959
async def test_t959_sse_ring_eviction_is_counted_not_silent() -> None:
    stack = await _stack(frame_limit=2)
    _open_record(stack)
    _pair(stack)
    for index in range(3):
        _message(stack.cdp, "100", f"m{index}", ts=101.0 + index)

    frames = _frames(stack)
    assert frames["count"] == 2
    assert frames["dropped"] == 1
    assert frames["oldest_seq"] == 2
    assert [frame["payload"] for frame in frames["frames"]] == ["m1", "m2"]
    assert _connection(stack)["events"] == 3


# --------------------------------------------------------------------------- T-960
async def test_t960_unknown_request_id_messages_are_counted_and_store_nothing() -> None:
    stack = await _stack()
    _open_record(stack)
    _pair(stack)

    _message(stack.cdp, "999", "ghost")
    assert _frames(stack)["count"] == 0
    assert stack.bridge.stats()["unknown"] == 1


# --------------------------------------------------------------------------- T-971
async def test_t971_total_frames_does_not_double_count_and_has_more_is_explicit() -> None:
    stack = await _stack()
    _open_record(stack)
    assert _connection(stack)["total_frames"] == 0
    stack.ingest.stream_capture(stack.session, "sse_1", "available", None)
    for index in range(2):
        stack.ingest.stream_frame(
            stack.session, _sse_frame("sse_1", f"m{index}", index + 1, stack.ticker.now)
        )

    connection = _connection(stack)
    assert connection["received"] == 2
    assert connection["events"] == 2
    assert connection["total_frames"] == 2  # received == events, counted once

    first = _frames(stack, limit=1)
    assert first["has_more"] is True
    second = _frames(stack, since_seq=1, limit=1)
    assert second["has_more"] is False


# ------------------------------------------------------- capture-state legality
async def test_promote_capture_legality_and_idempotency() -> None:
    stack = await _stack()
    with pytest.raises(PageHandError) as missing:
        stack.store.promote_capture(stack.session.session_id, "sse_missing", "available")
    assert missing.value.code is ErrorCode.NETWORK_STREAM_NOT_FOUND

    stack.ingest.stream_open(stack.session, IngestStream("ws_only", kind="ws", url=URL))
    with pytest.raises(PageHandError) as kind_error:
        stack.store.promote_capture(stack.session.session_id, "ws_only", "available")
    assert kind_error.value.code is ErrorCode.SCHEMA_INVALID

    _open_record(stack)
    with pytest.raises(PageHandError) as no_reason:
        stack.store.promote_capture(stack.session.session_id, "sse_1", "unavailable")
    assert no_reason.value.code is ErrorCode.SCHEMA_INVALID

    with pytest.raises(PageHandError) as bad_value:
        stack.store.promote_capture(stack.session.session_id, "sse_1", "maybe", "x")
    assert bad_value.value.code is ErrorCode.SCHEMA_INVALID

    promoted = stack.store.promote_capture(
        stack.session.session_id, "sse_1", "available", "stale_reason_is_dropped"
    )
    assert promoted.capture == "available" and promoted.capture_reason is None
    assert stack.store.promote_capture(stack.session.session_id, "sse_1", "available") == promoted

    pending = stack.store.promote_capture(
        stack.session.session_id, "sse_1", "unavailable", "no_event_observed"
    )
    assert pending.capture == "unavailable"
    assert pending.capture_reason == "no_event_observed"

    stack.ingest.stream_close(stack.session, "sse_1", "stream_end")
    with pytest.raises(PageHandError) as closed:
        stack.store.promote_capture(stack.session.session_id, "sse_1", "available")
    assert closed.value.code is ErrorCode.NETWORK_STREAM_CLOSED
    assert stack.service.connections(stack.session.session_id, kind="sse")["count"] == 1


# --------------------------------------------- correlation: ambiguous / missing
async def test_correlation_ambiguity_and_missing_record_are_named() -> None:
    stack = await _stack()
    _open_record(stack, "sse_a")
    _open_record(stack, "sse_b")
    stack.bridge.observe_response("sse_a", URL, SSE, stack.ticker.now)
    stack.bridge.observe_response("sse_b", URL, SSE, stack.ticker.now)

    _response(stack.cdp, "100")  # one CDP response, two records
    rows = stack.service.connections(stack.session.session_id, kind="sse")["connections"]
    assert [row["capture"] for row in rows] == ["unavailable", "unavailable"]
    assert {row["capture_reason"] for row in rows} == {"correlation_ambiguous"}
    assert stack.bridge.stats()["ambiguous"] == 1
    assert _frames(stack, "sse_a")["count"] == 0

    _response(stack.cdp, "200", url="https://app.test/other", ts=400.0)
    assert stack.bridge.stats()["pending_candidates"] == 1
    stack.bridge.expire(stack.ticker.now + 310_001)
    assert stack.bridge.stats()["missing"] == 1  # no record ever arrived for that URL


async def test_pending_record_times_out_open_with_no_event_observed() -> None:
    stack = await _stack()
    _open_record(stack)
    stack.bridge.observe_response("sse_1", URL, SSE, stack.ticker.now)

    connection = _connection(stack)
    assert connection["capture"] == "unavailable"
    assert connection["capture_reason"] == "awaiting_correlation"

    stack.bridge.expire(stack.ticker.now + 10_001)
    timed_out = _connection(stack)
    assert timed_out["closed"] is False  # the link timeout never closes the stream
    assert timed_out["capture"] == "unavailable"
    assert timed_out["capture_reason"] == "no_event_observed"


# ------------------------------------------------------------ failure / detach
async def test_loading_failed_closes_with_network_error() -> None:
    stack = await _stack()
    _open_record(stack)
    _pair(stack)
    stack.cdp.emit(
        "Network.loadingFailed",
        {"requestId": "100", "timestamp": 200.0, "errorText": "aborted"},
    )
    connection = _connection(stack)
    assert connection["closed"] is True
    assert connection["reason"] == "network_error"


async def test_detach_marks_capture_detached_and_closes_once() -> None:
    stack = await _stack()
    _open_record(stack)
    _pair(stack)
    _message(stack.cdp, "100", "one")

    stack.bridge.detach()
    connection = _connection(stack)
    assert connection["capture"] == "unavailable"
    assert connection["capture_reason"] == "capture_detached"
    assert connection["closed"] is True
    assert connection["reason"] == "capture_detached"
    assert _frames(stack)["count"] == 1

    stack.bridge.detach()  # idempotent teardown
    await stack.bridge.drain()


async def test_session_shutdown_closes_with_the_existing_session_reason() -> None:
    stack = await _stack()
    _open_record(stack)
    _pair(stack)

    stack.bridge.shutdown()
    connection = _connection(stack)
    assert connection["closed"] is True
    assert connection["reason"] == "session_close"


async def test_source_disabled_engine_keeps_the_honest_no_producer_reason() -> None:
    stack = await _stack(attach=False)
    await stack.bridge.attach(Emitter())  # no CDP surface at all

    _open_record(stack)
    stack.bridge.observe_response("sse_1", URL, SSE, 1_001)
    connection = _connection(stack)
    assert connection["capture"] == "unavailable"
    assert connection["capture_reason"] == "no_event_source_producer"
    assert connection["events"] == 0


async def test_source_detach_removes_every_cdp_listener() -> None:
    stack = await _stack()
    assert stack.cdp.count("Network.eventSourceMessageReceived") == 1
    assert stack.cdp.sent == ["Network.enable"]
    stack.bridge.shutdown()
    assert stack.cdp.count("Network.eventSourceMessageReceived") == 0
    await stack.bridge.drain()
    assert stack.cdp.detached == 1


# --------------------------------------------------------------------------- helpers
def _sse_frame(connection_id: str, data: str, ordinal: int, at_ms: int) -> IngestFrame:
    payload = data.encode("utf-8")
    return IngestFrame(
        connection_id=connection_id,
        size=len(payload),
        payload=payload,
        at_ms=at_ms,
        event="message",
        uid=f"sse:{connection_id}:{ordinal}",
        wire="sse",
    )


# ------------------------------------------------- Guardian Step 3/4 fixes (P1)
async def test_early_event_before_the_record_offer_is_replayed_in_order() -> None:
    """F-002: ``responseReceived -> event -> observe_response`` loses nothing."""
    stack = await _stack()
    _response(stack.cdp, "100")
    _message(stack.cdp, "100", '{"n":1}', event="update", event_id="1", ts=101.0)
    _message(stack.cdp, "100", "second", ts=101.5)

    stats = stack.bridge.stats()
    assert stats["links"] == 0  # nothing is stored before a verified link
    assert stats["unknown"] == 0 and stats["early"] == 2
    assert stack.bridge.stats()["early"] == 2

    _open_record(stack)
    stack.bridge.observe_response("sse_1", URL, SSE, stack.ticker.now)

    connection = _connection(stack)
    assert connection["capture"] == "available"
    assert connection["events"] == 2
    frames = _frames(stack)["frames"]
    assert [frame["payload"] for frame in frames] == ['{"n":1}', "second"]
    assert [frame["uid"] for frame in frames] == ["sse:sse_1:1", "sse:sse_1:2"]
    assert [frame["id"] for frame in frames] == ["1", None]
    assert stack.bridge.stats()["early_dropped"] == 0


async def test_cdp_session_close_event_marks_capture_detached() -> None:
    """F-003: the real ``CDPSession`` ``close`` event detaches the producer."""
    stack = await _stack()
    _open_record(stack)
    _pair(stack)
    _message(stack.cdp, "100", "one")
    assert stack.cdp.count("close") == 1

    stack.cdp.emit("close")

    connection = _connection(stack)
    assert connection["capture"] == "unavailable"
    assert connection["capture_reason"] == "capture_detached"
    assert connection["closed"] is True
    assert connection["reason"] == "capture_detached"
    assert _frames(stack)["count"] == 1  # captured frames stay readable
    assert stack.cdp.count("Network.eventSourceMessageReceived") == 0
    _message(stack.cdp, "100", "after-close", ts=201.0)
    assert _frames(stack)["count"] == 1
    assert stack.cdp.detached == 0  # the engine dropped it; we do not detach again
    await stack.bridge.drain()


async def test_stale_pending_record_never_links_a_later_connection() -> None:
    """F-004: ``offer_record(req_1) -> offer_response(cdp_2)`` must not link."""
    stack = await _stack()
    _open_record(stack, "sse_1")
    stack.bridge.observe_response("sse_1", URL, SSE, 1_000)
    assert _connection(stack, 0)["capture_reason"] == "awaiting_correlation"

    stack.ticker.now = 4_000
    _response(stack.cdp, "200", ts=100.0)  # a later connection, same URL

    stale = _connection(stack, 0)
    assert stale["capture"] == "unavailable"
    assert stale["capture_reason"] == "no_event_observed"
    assert stack.bridge.stats()["stale"] == 1

    _open_record(stack, "sse_2")
    stack.bridge.observe_response("sse_2", URL, SSE, 4_000)
    _message(stack.cdp, "200", "kept", ts=100.5)

    rows = stack.service.connections(stack.session.session_id, kind="sse")["connections"]
    assert [row["capture"] for row in rows] == ["unavailable", "available"]
    assert _frames(stack, "sse_1")["count"] == 0
    assert _frames(stack, "sse_2")["frames"][0]["payload"] == "kept"


async def test_duplicate_pre_link_response_offer_is_counted_once() -> None:
    """F-005: a repeated ``responseReceived`` is one candidate, never ambiguity."""
    stack = await _stack()
    _response(stack.cdp, "100")
    _response(stack.cdp, "100", ts=100.0)

    assert stack.bridge.stats()["pending_candidates"] == 1
    assert stack.bridge.stats()["duplicates"] == 1
    assert stack.bridge.stats()["ambiguous"] == 0

    _open_record(stack)
    stack.bridge.observe_response("sse_1", URL, SSE, stack.ticker.now)

    assert _connection(stack)["capture"] == "available"
    assert stack.bridge.stats()["links"] == 1


async def test_event_that_races_the_cdp_offer_is_replayed_on_link() -> None:
    """F-002 (other half): a message can arrive while only the record exists."""
    stack = await _stack()
    _open_record(stack)
    stack.bridge.observe_response("sse_1", URL, SSE, stack.ticker.now)  # record first
    _message(stack.cdp, "100", "first", event="update", event_id="1")
    assert stack.bridge.stats()["early"] == 1
    assert stack.bridge.stats()["links"] == 0

    _response(stack.cdp, "100")

    assert _connection(stack)["capture"] == "available"
    frames = _frames(stack)["frames"]
    assert [frame["payload"] for frame in frames] == ["first"]
    assert frames[0]["uid"] == "sse:sse_1:1"


async def test_a_duplicate_early_event_is_replayed_once() -> None:
    stack = await _stack()
    _response(stack.cdp, "100")
    _message(stack.cdp, "100", "same", event="update", event_id="1")
    _message(stack.cdp, "100", "same", event="update", event_id="1", ts=101.5)

    _open_record(stack)
    stack.bridge.observe_response("sse_1", URL, SSE, stack.ticker.now)

    assert _frames(stack)["count"] == 1
    assert stack.bridge.stats()["duplicates"] == 1


async def test_a_finished_request_that_was_never_offered_stores_nothing() -> None:
    stack = await _stack()
    _open_record(stack)
    _pair(stack)

    stack.cdp.emit("Network.loadingFinished", {"requestId": "999", "timestamp": 300.0})

    assert stack.bridge.stats()["missing"] == 0
    assert _connection(stack)["closed"] is False
