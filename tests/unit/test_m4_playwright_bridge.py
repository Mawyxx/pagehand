"""M4-NET2B — the Playwright network bridge into ``NetworkIngest``.

Covers lock entries T-884…T-890, T-891/T-892, T-901…T-903 and T-908 at the
adapter edge: one record per request, one event pair, ordered duplicate headers,
bounded body capture, websocket lifecycle, clean teardown and the session epoch.
No real browser is used; the fake page is an event emitter only.
"""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Callable
from typing import Any

import pytest
from playwright.async_api import Error as PlaywrightError

from pagehand.adapters.memory.network import InMemoryNetworkRecorder
from pagehand.adapters.memory.streams import InMemoryStreamStore
from pagehand.adapters.playwright.page_handle import PlaywrightPage
from pagehand.adapters.playwright.recorder import PlaywrightNetworkBridge
from pagehand.application.audit import AuditLog
from pagehand.application.events import EventService
from pagehand.application.navigation import NavigationSupervisor
from pagehand.application.network import NetworkService
from pagehand.application.network_ingest import IngestFrame, IngestStream, NetworkIngest
from pagehand.application.session import Session, SessionRegistry
from pagehand.composition import build_app
from pagehand.config import Config
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Navigation
from pagehand.domain.network_filter import compile_filter
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper, SeqIdGenerator
from tests.fakes.extractor import FakeExtractor

SECRET = "SECRET123"


class Emitter:
    """Minimal Playwright emitter: on/remove_listener/emit with handler lists."""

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


class FakeRequest:
    def __init__(
        self,
        url: str = "https://app.test/api/items",
        *,
        method: str = "GET",
        resource_type: str = "xhr",
        headers: tuple[tuple[str, str], ...] = (),
        body: bytes | None = None,
        sizes: int | None = 5,
        timing: dict[str, float] | None = None,
        navigation: bool = False,
        failure: str | None = None,
        redirects: tuple[FakeRequest, ...] = (),
        gate: asyncio.Event | None = None,
        gate_headers: asyncio.Event | None = None,
        fail_headers: bool = False,
        frame: object | None = None,
    ) -> None:
        self.url = url
        self.method = method
        self.resource_type = resource_type
        self.headers = {name.lower(): value for name, value in headers}
        self._body = body
        self.body_reads = 0
        self._headers = headers
        self._sizes = sizes
        self.timing = timing or {}
        self._navigation = navigation
        self.failure = failure
        self.redirected_from = redirects[0] if redirects else None
        self.frame = frame
        self._gate = gate
        self._size_calls = 0
        self._gate_headers = gate_headers
        self._fail_headers = fail_headers
        self.existing_response: FakeResponse | None = None

    @property
    def post_data_buffer(self) -> bytes | None:
        self.body_reads += 1
        return self._body

    async def headers_array(self) -> list[dict[str, str]]:
        if self._gate_headers is not None:
            await self._gate_headers.wait()
        if self._fail_headers:
            raise PlaywrightError("headers unavailable")
        return [{"name": name, "value": value} for name, value in self._headers]

    async def sizes(self) -> dict[str, int]:
        self._size_calls += 1
        # A response read parks here; the request path never calls sizes().
        if self._gate is not None and self._size_calls >= 1:
            await self._gate.wait()
        if self._sizes is None:
            raise PlaywrightError("sizes unavailable")
        request_size = len(self._body) if self._body is not None else 0
        return {"requestBodySize": request_size, "responseBodySize": self._sizes}

    def is_navigation_request(self) -> bool:
        return self._navigation


class BrokenBodyRequest(FakeRequest):
    """A request whose body property cannot be read (honest unavailable reason)."""

    @property
    def post_data_buffer(self) -> bytes | None:
        raise PlaywrightError("buffer unavailable")


class FakeResponse(Emitter):
    def __init__(
        self,
        request: FakeRequest,
        *,
        status: int = 200,
        headers: tuple[tuple[str, str], ...] = (),
        body: bytes = b"hello",
        url: str = "",
        fail_body: bool = False,
    ) -> None:
        super().__init__()
        self.request = request
        self.status = status
        self.status_text = "OK"
        self.headers = {name.lower(): value for name, value in headers}
        self._headers = headers
        self.url = url or request.url
        self._body = body
        self._fail_body = fail_body
        self.body_calls = 0

    async def headers_array(self) -> list[dict[str, str]]:
        return [{"name": name, "value": value} for name, value in self._headers]

    async def body(self) -> bytes:
        self.body_calls += 1
        if self._fail_body:
            raise PlaywrightError("body unavailable")
        return self._body


class FakeWebSocket(Emitter):
    def __init__(self, url: str = "wss://app.test/socket") -> None:
        super().__init__()
        self.url = url


class SpyIngest:
    """Delegate to the real ingest and record the websocket call order."""

    def __init__(self, inner: NetworkIngest) -> None:
        self.inner = inner
        self.calls: list[tuple[object, ...]] = []

    def stream_open(self, session: Session, stream: Any) -> dict[str, object]:
        self.calls.append(("open", stream.connection_id))
        return self.inner.stream_open(session, stream)

    def stream_frame(self, session: Session, frame: IngestFrame) -> None:
        self.calls.append(("frame", frame.connection_id, frame.direction, frame.opcode, frame.size))
        self.inner.stream_frame(session, frame)

    def stream_close(self, session: Session, connection_id: str, reason: str) -> dict[str, object]:
        self.calls.append(("close", connection_id, reason))
        return self.inner.stream_close(session, connection_id, reason)

    def request_started(self, session: Session, request: Any) -> object:
        return self.inner.request_started(session, request)

    def request_headers(
        self, session: Session, request_id: str, headers: tuple[tuple[str, str], ...]
    ) -> object:
        return self.inner.request_headers(session, request_id, headers)

    def response_received(self, session: Session, request_id: str, response: Any) -> object:
        return self.inner.response_received(session, request_id, response)

    def request_failed(self, session: Session, request_id: str, error: object) -> object:
        return self.inner.request_failed(session, request_id, error)


async def _stack(
    *,
    bounds: NetworkBounds | None = None,
    ingest: NetworkIngest | None = None,
    audit: AuditLog | None = None,
) -> tuple[Session, InMemoryNetworkRecorder, EventService, NetworkService, NetworkIngest]:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    resolved = bounds or NetworkBounds()
    recorder = InMemoryNetworkRecorder(bounds=resolved)
    events = EventService(clock)
    writer = ingest or NetworkIngest(
        recorder, sessions, events, InMemoryStreamStore(), bounds=resolved
    )
    service = NetworkService(recorder, sessions, bounds=resolved, audit=audit or AuditLog())
    return session, recorder, events, service, writer


async def _bridge(
    *,
    bounds: NetworkBounds | None = None,
    ingest: NetworkIngest | None = None,
) -> tuple[PlaywrightNetworkBridge, Emitter, Session, InMemoryNetworkRecorder, EventService]:
    session, recorder, events, _service, writer = await _stack(bounds=bounds, ingest=ingest)
    page = Emitter()
    bridge = PlaywrightNetworkBridge(writer, session, SeqIdGenerator(), bounds=bounds)
    await bridge.attach(page)
    return bridge, page, session, recorder, events


def _network_events(events: EventService, session: Session) -> list[dict[str, object]]:
    payload = events.poll(session, None, 100)
    return [item for item in payload["events"] if item["kind"] in {"request", "response"}]


async def test_request_response_is_one_record_and_one_event_pair() -> None:
    bridge, page, session, recorder, events = await _bridge()
    request = FakeRequest(headers=(("Accept", "application/json"),))
    page.emit("request", request)
    await bridge.drain()

    listed = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    )
    assert len(listed.records) == 1
    request_id = listed.records[0].request_id
    assert listed.records[0].seq == 1
    assert [item["kind"] for item in _network_events(events, session)] == ["request"]

    response = FakeResponse(request, status=201, headers=(("Content-Type", "application/json"),))
    page.emit("response", response)
    await bridge.drain()

    listed = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    )
    assert len(listed.records) == 1
    assert listed.records[0].request_id == request_id
    assert listed.records[0].status == 201
    assert recorder.stats(session.session_id, network_seq=session.network_seq).appended == 1
    assert [item["kind"] for item in _network_events(events, session)] == ["request", "response"]
    assert session.network_seq == 1


async def test_duplicate_response_updates_one_record_and_one_event_set() -> None:
    bridge, page, session, recorder, events = await _bridge()
    request = FakeRequest()
    page.emit("request", request)
    await bridge.drain()
    page.emit("response", FakeResponse(request, status=200))
    page.emit("response", FakeResponse(request, status=200))
    await bridge.drain()

    listed = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    )
    assert len(listed.records) == 1
    assert recorder.stats(session.session_id, network_seq=session.network_seq).appended == 1
    assert [item["kind"] for item in _network_events(events, session)] == ["request", "response"]


async def test_response_emitted_while_the_request_gate_is_blocked_is_not_dropped() -> None:
    """P1: a real response may overtake its request only by waiting, never by dropping."""
    bridge, page, session, recorder, events = await _bridge()
    gate = asyncio.Event()
    request = FakeRequest(gate_headers=gate, sizes=4)
    response = FakeResponse(request, status=207, body=b"late", url="https://app.test/late")
    page.emit("request", request)
    page.emit("response", response)
    # Both tasks are queued; the request task is parked inside headers_array()
    # while the response task has already called ready().
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert response.body_calls == 0
    gate.set()
    await bridge.drain()

    listed = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    )
    assert len(listed.records) == 1
    record = listed.records[0]
    assert record.status == 207
    assert record.response_body.data == b"late"
    assert record.response_bytes == 4
    assert [item["kind"] for item in _network_events(events, session)] == ["request", "response"]
    assert recorder.stats(session.session_id, network_seq=session.network_seq).appended == 1
    assert session.network_seq == 1


async def test_encoded_size_below_the_decoded_body_is_stored_not_capped() -> None:
    """P1: a gzip/chunked body is decoded; wire size is not the payload size."""
    bridge, page, session, recorder, _events = await _bridge()
    request = FakeRequest(sizes=10)
    decoded = b"x" * 100
    response = FakeResponse(
        request,
        headers=(("Content-Type", "text/plain"), ("Content-Encoding", "gzip")),
        body=decoded,
    )
    page.emit("request", request)
    page.emit("response", response)
    await bridge.drain()

    assert response.body_calls == 1
    record = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    ).records[0]
    assert record.response_bytes == 10
    assert record.response_body_bytes == 100
    assert record.response_body.available is True
    assert record.response_body.truncated is False
    assert record.response_body.data == decoded


async def test_reported_zero_with_a_body_is_stored_not_capped() -> None:
    """P1: a zero/unknown transfer size never implies an empty body."""
    bridge, page, session, recorder, _events = await _bridge()
    request = FakeRequest(sizes=0)
    response = FakeResponse(request, body=b"payload")
    page.emit("request", request)
    page.emit("response", response)
    await bridge.drain()

    record = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    ).records[0]
    assert record.response_bytes == 0
    assert record.response_body_bytes == 7
    assert record.response_body.available is True
    assert record.response_body.data == b"payload"


async def test_response_body_that_exceeds_the_cap_despite_the_report_is_not_sliced() -> None:
    bounds = NetworkBounds(body_artifact_max=8)
    bridge, page, session, recorder, _events = await _bridge(bounds=bounds)
    request = FakeRequest(sizes=4)
    response = FakeResponse(request, body=b"x" * 100)
    page.emit("request", request)
    page.emit("response", response)
    await bridge.drain()

    assert response.body_calls == 1
    record = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    ).records[0]
    assert record.response_bytes == 4
    assert record.response_body_bytes == 100
    assert record.response_body.available is False
    assert record.response_body.truncated is True
    assert record.response_body.unavailable_reason == "capture_cap"
    assert record.response_body.data is None


async def test_response_never_overtakes_its_request_record() -> None:
    bridge, page, session, recorder, _events = await _bridge()
    request = FakeRequest(sizes=0)
    page.emit("request", request)
    page.emit("response", FakeResponse(request, status=204, body=b""))
    await bridge.drain()

    listed = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    )
    assert len(listed.records) == 1
    assert listed.records[0].status == 204


class FailingIngest(SpyIngest):
    """Raise from request start to exercise the synchronous callback failure path."""

    def request_started(self, session: Session, request: Any) -> object:
        raise PageHandError(ErrorCode.SESSION_NOT_FOUND, "session is gone")


async def test_request_ingest_failure_is_counted_and_never_raises_in_the_callback() -> None:
    session, recorder, _events, _service, writer = await _stack()
    page = Emitter()
    bridge = PlaywrightNetworkBridge(
        FailingIngest(writer),
        session,
        SeqIdGenerator(),  # type: ignore[arg-type]
    )
    await bridge.attach(page)
    page.emit("request", FakeRequest())
    await bridge.drain()

    assert bridge.failures == 1
    assert bridge.pending == 0
    listed = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    )
    assert list(listed.records) == []


async def test_unreadable_request_buffer_is_an_honest_unavailable_body() -> None:
    """P2: a buffer the browser does not expose is reported, never guessed."""
    bridge, page, session, recorder, _events = await _bridge()
    request = BrokenBodyRequest(method="POST")
    page.emit("request", request)
    await bridge.drain()

    record = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    ).records[0]
    assert record.request_body.available is False
    assert record.request_body.truncated is False
    assert record.request_body.unavailable_reason == "capture_failed"
    assert record.request_bytes == 0


async def test_in_flight_request_is_visible_with_status_none_before_any_response() -> None:
    """P2: the record and request event exist at request start, not at completion."""
    bridge, page, session, recorder, events = await _bridge()
    request = FakeRequest(url="https://app.test/long-poll")
    page.emit("request", request)

    listed = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    )
    assert len(listed.records) == 1
    record = listed.records[0]
    assert record.request_id == "req_1"
    assert record.status is None
    assert record.url == "https://app.test/long-poll"
    assert [item["kind"] for item in _network_events(events, session)] == ["request"]
    # The request path never awaited Request.sizes(); only headers are enriched.
    assert request._size_calls == 0
    assert bridge.pending == 1

    await bridge.drain()
    after = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    )
    assert after.records[0].status is None
    assert session.network_seq == 1


async def test_failed_post_keeps_its_request_body() -> None:
    """P2: a failed request keeps the body captured at start."""
    bridge, page, session, recorder, _events = await _bridge()
    payload = b"token=" + SECRET.encode()
    request = FakeRequest(method="POST", body=payload, failure="net::ERR_FAILED")
    page.emit("request", request)
    page.emit("requestfailed", request)
    await bridge.drain()

    record = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    ).records[0]
    assert record.failed is True
    assert record.error == "net::ERR_FAILED"
    assert record.method == "POST"
    assert record.request_bytes == len(payload)
    assert record.request_body.available is True
    assert record.request_body.data == payload


async def test_request_spanning_a_navigation_keeps_its_start_navigation_and_tab() -> None:
    """P2: attribution is fixed when the request starts, not when it drains."""
    bridge, page, session, recorder, _events = await _bridge()
    session.navigation_id = "nav_start"
    start_tab = session.tab_id
    request = FakeRequest(url="https://app.test/slow")
    page.emit("request", request)

    session.navigation_id = "nav_next"
    session.tab_id = "tab_other"
    await bridge.drain()

    record = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    ).records[0]
    assert record.navigation_id == "nav_start"
    assert record.tab_id == start_tab


async def test_request_failed_wins_the_order_race_and_is_idempotent() -> None:
    bridge, page, session, recorder, _events = await _bridge()
    request = FakeRequest(failure="net::ERR_FAILED")
    page.emit("request", request)
    page.emit("requestfailed", request)
    page.emit("requestfailed", request)
    await bridge.drain()

    listed = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    )
    assert len(listed.records) == 1
    assert listed.records[0].failed is True
    assert listed.records[0].error == "net::ERR_FAILED"


async def test_ordered_duplicate_headers_and_values_stay_in_the_record_only() -> None:
    audit = AuditLog()
    session, recorder, events, service, writer = await _stack(audit=audit)
    page = Emitter()
    bridge = PlaywrightNetworkBridge(writer, session, SeqIdGenerator())
    await bridge.attach(page)
    request = FakeRequest(
        headers=(
            ("Authorization", f"Bearer {SECRET}"),
            ("Cookie", f"session={SECRET}"),
            ("X-Dup", "a"),
            ("X-Dup", "b"),
        ),
        body=b"password=" + SECRET.encode(),
        sizes=len(b'{"ok":true}'),
    )
    page.emit("request", request)
    await bridge.drain()
    response = FakeResponse(
        request,
        headers=(
            ("Set-Cookie", "a=1; Path=/"),
            ("Set-Cookie", "b=2; Path=/"),
            ("Content-Type", "application/json"),
        ),
        body=b'{"ok":true}',
    )
    page.emit("response", response)
    await bridge.drain()

    listed = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    )
    record = listed.records[0]
    assert record.request_header_list[:4] == (
        ("Authorization", f"Bearer {SECRET}"),
        ("Cookie", f"session={SECRET}"),
        ("X-Dup", "a"),
        ("X-Dup", "b"),
    )
    cookies = [pair for pair in record.response_header_list if pair[0] == "Set-Cookie"]
    assert cookies == [("Set-Cookie", "a=1; Path=/"), ("Set-Cookie", "b=2; Path=/")]
    assert record.request_headers["authorization"] == f"Bearer {SECRET}"
    assert record.request_headers["cookie"] == f"session={SECRET}"
    assert record.response_headers["set-cookie"] == "a=1; Path=/, b=2; Path=/"
    assert record.request_body.data == b"password=" + SECRET.encode()
    assert record.response_body.data == b'{"ok":true}'
    assert "***" not in json.dumps(record.to_dict())

    detail = service.get(session.session_id, record.request_id)
    assert detail["request_headers"]["authorization"] == f"Bearer {SECRET}"
    assert base64.b64decode(str(detail["body_b64"])) == b'{"ok":true}'
    assert base64.b64decode(str(detail["request_body_b64"])) == b"password=" + SECRET.encode()

    serialized_events = json.dumps(_network_events(events, session))
    assert SECRET not in serialized_events
    assert "***" not in serialized_events
    assert SECRET in json.dumps(detail)
    assert "***" not in json.dumps(detail)
    assert audit.tail(100) == []


async def test_t906_a_gigabyte_response_is_not_read_and_reports_capture_cap() -> None:
    bounds = NetworkBounds(body_capture_max=2 * 1024 * 1024, body_artifact_max=64 * 1024 * 1024)
    bridge, page, session, recorder, _events = await _bridge(bounds=bounds)
    request = FakeRequest(sizes=1024**3)
    response = FakeResponse(request, body=b"")
    page.emit("request", request)
    page.emit("response", response)
    await bridge.drain()

    assert response.body_calls == 0
    record = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    ).records[0]
    assert record.response_bytes == 1024**3
    assert record.response_body.available is False
    assert record.response_body.truncated is True
    assert record.response_body.unavailable_reason == "capture_cap"
    assert record.response_body.size == 0


async def test_body_above_artifact_max_is_not_read_and_reports_capture_cap() -> None:
    bounds = NetworkBounds(body_artifact_max=8)
    bridge, page, session, _recorder, _events = await _bridge(bounds=bounds)
    request = FakeRequest(sizes=100)
    response = FakeResponse(request, body=b"x" * 100)
    page.emit("request", request)
    page.emit("response", response)
    await bridge.drain()

    assert response.body_calls == 0
    listed = _recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    )
    record = listed.records[0]
    assert record.response_bytes == 100
    assert record.response_body.available is False
    assert record.response_body.truncated is True
    assert record.response_body.unavailable_reason == "capture_cap"
    assert record.response_body.size == 0


async def test_small_body_is_captured_completely() -> None:
    bridge, page, session, _recorder, _events = await _bridge()
    request = FakeRequest(sizes=7)
    response = FakeResponse(request, body=b"payload")
    page.emit("request", request)
    page.emit("response", response)
    await bridge.drain()

    assert response.body_calls == 1
    listed = _recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    )
    record = listed.records[0]
    assert record.response_body.available is True
    assert record.response_body.data == b"payload"


async def test_unknown_wire_size_with_a_body_is_stored_not_capped() -> None:
    """P1: an unreported transfer size is unknown, not a reason to discard a body."""
    bridge, page, session, _recorder, _events = await _bridge()
    request = FakeRequest(sizes=None)
    response = FakeResponse(request, headers=(), body=b"hello")
    response.headers = {}
    page.emit("request", request)
    page.emit("response", response)
    await bridge.drain()

    assert response.body_calls == 1
    listed = _recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    )
    record = listed.records[0]
    assert record.response_bytes == 0
    assert record.response_body_bytes == 5
    body = record.response_body
    assert body.available is True
    assert body.truncated is False
    assert body.data == b"hello"


async def test_content_length_is_the_size_fallback_when_sizes_fail() -> None:
    bridge, page, session, _recorder, _events = await _bridge()
    request = FakeRequest(sizes=None)
    response = FakeResponse(
        request, headers=(("Content-Type", "text/plain"), ("Content-Length", "3")), body=b"abc"
    )
    page.emit("request", request)
    page.emit("response", response)
    await bridge.drain()

    assert response.body_calls == 1
    listed = _recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    )
    assert listed.records[0].response_body.data == b"abc"


async def test_websocket_open_frames_close_maps_to_one_connection_in_order() -> None:
    session, recorder, events, _service, writer = await _stack()
    spy = SpyIngest(writer)
    page = Emitter()
    bridge = PlaywrightNetworkBridge(spy, session, SeqIdGenerator())  # type: ignore[arg-type]
    await bridge.attach(page)
    socket = FakeWebSocket()
    page.emit("websocket", socket)
    socket.emit("framesent", "abc")
    socket.emit("framereceived", b"\x00\x01")
    socket.emit("close", socket)
    await bridge.drain()

    assert [call[0] for call in spy.calls].count("open") == 1
    connection_id = str(spy.calls[0][1])
    assert spy.calls[1:] == [
        ("frame", connection_id, "sent", "text", 3),
        ("frame", connection_id, "received", "binary", 2),
        ("close", connection_id, "remote_close"),
    ]
    assert socket.count("framesent") == 0
    assert socket.count("framereceived") == 0
    assert socket.count("close") == 0
    assert recorder.stats(session.session_id, network_seq=session.network_seq).appended == 0
    assert _network_events(events, session) == []


async def test_frame_at_the_cap_is_accepted_and_above_it_is_capped_not_failed() -> None:
    """P3: the acceptance cap is enforced; a cap hit is a drop, not a failure."""
    bounds = NetworkBounds(frame_payload_max=8)
    session, recorder, events, _service, writer = await _stack(bounds=bounds)
    spy = SpyIngest(writer)
    page = Emitter()
    bridge = PlaywrightNetworkBridge(
        spy,
        session,
        SeqIdGenerator(),
        bounds=bounds,  # type: ignore[arg-type]
    )
    await bridge.attach(page)
    socket = FakeWebSocket()
    page.emit("websocket", socket)
    socket.emit("framesent", "12345678")
    socket.emit("framesent", "123456789")
    await bridge.drain()

    connection_id = str(spy.calls[0][1])
    assert spy.calls[1:] == [
        ("frame", connection_id, "sent", "text", 8),
        ("frame", connection_id, "sent", "text", 9),
    ]
    assert bridge.failures == 0
    assert bridge.dropped == 1
    assert bridge.capped == 1
    assert recorder.stats(session.session_id, network_seq=session.network_seq).appended == 0
    assert _network_events(events, session) == []


async def test_closed_bridge_ignores_every_late_callback_and_is_idempotent() -> None:
    bridge, page, _session, _recorder, _events = await _bridge()
    handlers = {event: list(page.listeners[event]) for event in page.listeners}
    await bridge.close()
    assert bridge.pending == 0
    assert bridge.failures == 0
    assert bridge.dropped == 0

    handlers["request"][0](FakeRequest())
    handlers["requestfailed"][0](FakeRequest())
    handlers["websocket"][0](FakeWebSocket())
    handlers["response"][0](object())
    await bridge.drain()
    assert bridge.pending == 0

    bridge.unbind()  # already closed
    await bridge.attach(page)  # already closed
    assert page.count("request") == 0


async def test_response_without_a_request_is_counted_as_dropped() -> None:
    bridge, page, _session, _recorder, _events = await _bridge()
    page.emit("response", object())
    await bridge.drain()
    assert bridge.dropped == 1
    assert bridge.pending == 0


async def test_request_id_cache_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    import pagehand.adapters.playwright.recorder as recorder_module

    monkeypatch.setattr(recorder_module, "_REQUEST_ID_CACHE", 1)
    bridge, page, session, recorder, _events = await _bridge()
    page.emit("request", FakeRequest(url="https://app.test/one"))
    page.emit("request", FakeRequest(url="https://app.test/two"))
    await bridge.drain()

    listed = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    )
    assert {record.request_id for record in listed.records} == {"req_1", "req_2"}
    assert len(bridge._request_ids) == 1


async def test_close_before_attach_is_harmless() -> None:
    _session, _recorder, _events, _service, writer = await _stack()
    bridge = PlaywrightNetworkBridge(writer, _session, SeqIdGenerator())
    await bridge.close()
    assert bridge.pending == 0


async def test_frame_after_close_is_dropped_without_a_crash_or_task() -> None:
    session, _recorder, _events, _service, writer = await _stack()
    spy = SpyIngest(writer)
    page = Emitter()
    bridge = PlaywrightNetworkBridge(spy, session, SeqIdGenerator())  # type: ignore[arg-type]
    await bridge.attach(page)
    socket = FakeWebSocket()
    page.emit("websocket", socket)
    handler = socket.listeners["framesent"][0]
    bridge.unbind()
    handler("late")
    assert [call[0] for call in spy.calls] == ["open", "close"]
    assert bridge.pending == 0


async def test_unbind_closes_open_streams_with_a_session_reason() -> None:
    session, _recorder, _events, _service, writer = await _stack()
    spy = SpyIngest(writer)
    page = Emitter()
    bridge = PlaywrightNetworkBridge(spy, session, SeqIdGenerator())  # type: ignore[arg-type]
    await bridge.attach(page)
    page.emit("websocket", FakeWebSocket())
    connection_id = str(spy.calls[0][1])

    bridge.unbind()
    assert spy.calls[-1] == ("close", connection_id, "session_close")


async def test_unbind_removes_handlers_and_ignores_late_callbacks() -> None:
    bridge, page, session, recorder, _events = await _bridge()
    assert page.count("request") == 1
    handler = page.listeners["request"][0]
    bridge.unbind()
    assert page.count("request") == 0
    handler(FakeRequest())
    await bridge.drain()
    listed = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    )
    assert list(listed.records) == []
    assert bridge.pending == 0
    await bridge.close()  # idempotent

    handler(FakeRequest())
    assert bridge.pending == 0


async def test_close_cancels_a_blocked_response_read_without_leaking() -> None:
    bridge, page, _session, _recorder, _events = await _bridge()
    gate = asyncio.Event()
    request = FakeRequest(gate=gate)
    page.emit("request", request)
    await bridge.drain()
    page.emit("response", FakeResponse(request))
    await asyncio.sleep(0)
    assert bridge.pending == 1

    await bridge.close()
    assert bridge.pending == 0
    gate.set()
    await asyncio.sleep(0)
    assert bridge.pending == 0


async def test_navigation_advances_the_session_epoch_before_the_next_record() -> None:
    session, recorder, events, _service, writer = await _stack()
    supervisor = NavigationSupervisor(FakeClock(), events=events)
    supervisor.note(
        session,
        Navigation(navigation_id="nav_b", from_url="https://a.test/", to_url="https://b.test/"),
    )
    assert session.network_seq == 1

    page = Emitter()
    bridge = PlaywrightNetworkBridge(writer, session, SeqIdGenerator())
    await bridge.attach(page)
    page.emit("request", FakeRequest())
    await bridge.drain()
    first = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    ).records[0]
    page.emit("request", FakeRequest(url="https://app.test/second"))
    await bridge.drain()
    second = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=first.seq,
        network_seq=session.network_seq,
    ).records[0]

    assert first.seq == 2
    assert second.seq == 3
    assert session.network_seq == 3
    assert not hasattr(bridge, "_seq")
    assert not hasattr(bridge, "_counter")


async def test_playwright_page_binds_and_closes_the_bridge() -> None:
    class FakeBridge:
        def __init__(self) -> None:
            self.page: object | None = None
            self.closed = 0
            self.unbound = 0
            self.order: list[str] = []

        async def attach(self, page: object) -> None:
            self.page = page

        def unbind(self) -> None:
            self.unbound += 1
            self.order.append("unbind")

        async def close(self) -> None:
            self.closed += 1
            self.order.append("close")

    clock = FakeClock()
    playwright_page = Emitter()
    playwright_page.close = _async_noop  # type: ignore[attr-defined]
    page = PlaywrightPage(playwright_page, clock, SeqIdGenerator())
    bridge = FakeBridge()
    await page.bind_network(bridge)
    await page.bind_network(FakeBridge())  # second bind is a no-op
    assert bridge.page is playwright_page

    await page.close()
    assert bridge.unbound == 1
    assert bridge.closed == 1
    assert bridge.order == ["unbind", "close"]


async def test_bind_network_maps_browser_events_through_the_composition_root() -> None:
    page = _BindablePage()
    driver = _MultiPageDriver(page)
    clock = FakeClock()
    app = await build_app(
        Config(real_io=False),
        driver=driver,  # type: ignore[arg-type]
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.ok is True and opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        assert page.bridge is not None
        request = FakeRequest(
            url="https://app.test/live", headers=(("X-Test", "1"),), sizes=len(b"ok")
        )
        page.emit("request", request)
        await page.bridge.drain()
        page.emit("response", FakeResponse(request, status=202, body=b"ok"))
        await page.bridge.drain()

        listed = app.network.list(session_id)
        assert [row["request_id"] for row in listed["records"]] == ["req_1"]
        assert listed["records"][0]["status"] == 202
        detail = app.network.get(session_id, str(listed["records"][0]["request_id"]))
        assert base64.b64decode(str(detail["body_b64"])) == b"ok"

        await app.sessions.suspend(session_id)
        resumed = await app.sessions.resume(session_id)
        assert driver.pages[-1].bridge is not None
        assert driver.pages[-1].bridge is not page.bridge
        driver.pages[-1].emit("request", FakeRequest(url="https://app.test/after-resume"))
        await driver.pages[-1].bridge.drain()
        assert len(app.network.list(session_id)["records"]) == 2
        assert resumed.network_seq == 2
    finally:
        await app.close()


class _BindablePage(FakePage):
    """FakePage plus the Playwright emitter surface the bridge needs."""

    def __init__(self) -> None:
        super().__init__()
        self.listeners: dict[str, list[Callable[..., object]]] = {}
        self.bridge: PlaywrightNetworkBridge | None = None

    def on(self, event: str, handler: Callable[..., object]) -> None:
        self.listeners.setdefault(event, []).append(handler)

    def remove_listener(self, event: str, handler: Callable[..., object]) -> None:
        handlers = self.listeners.get(event, [])
        if handler in handlers:
            handlers.remove(handler)

    def emit(self, event: str, *args: object) -> None:
        for handler in list(self.listeners.get(event, [])):
            handler(*args)

    async def bind_network(self, bridge: PlaywrightNetworkBridge) -> None:
        self.bridge = bridge
        await bridge.attach(self)


class _MultiPageDriver:
    def __init__(self, page: _BindablePage) -> None:
        self.pages = [page]
        self._fallback = page

    async def open_page(self, options: object) -> _BindablePage:
        if len(self.pages) == 1 and self.pages[0].closed:
            self.pages.append(_BindablePage())
        return self.pages[-1]

    async def close(self) -> None:
        return None


async def _async_noop() -> None:
    return None


async def test_redirect_chain_timing_initiator_and_navigation_are_mapped() -> None:
    bridge, page, session, recorder, _events = await _bridge()
    first = FakeRequest(url="https://app.test/start")
    first.existing_response = FakeResponse(first, status=302, url="https://app.test/start")
    final = FakeRequest(
        url="https://app.test/final",
        redirects=(first,),
        timing={"requestStart": 1.5, "responseEnd": 4.0, "negative": -1, "text": "x"},
        navigation=True,
        frame=type("Frame", (), {"url": "https://app.test/frame"})(),
    )
    page.emit("request", final)
    await bridge.drain()
    response = FakeResponse(final, status=200, headers=(("Content-Type", "text/html"),))
    page.emit("response", response)
    await bridge.drain()

    record = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    ).records[0]
    assert record.from_navigation is True
    assert record.navigation_id == session.navigation_id
    assert record.initiator["type"] == "navigation"
    assert record.initiator["frame_url"] == "https://app.test/frame"
    assert record.redirect_chain == (
        {"url": "https://app.test/start", "method": "GET", "status": 302},
    )
    assert record.timing == {"requestStart": 1, "responseEnd": 4}
    assert record.mime_type == "text/html"


async def test_header_array_failure_falls_back_to_the_object_form() -> None:
    bridge, page, session, recorder, _events = await _bridge()
    request = FakeRequest(headers=(("X-Test", "1"),), fail_headers=True)
    page.emit("request", request)
    await bridge.drain()
    page.emit("response", FakeResponse(request, fail_body=True))
    await bridge.drain()

    record = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    ).records[0]
    assert record.request_header_list == (("x-test", "1"),)
    assert record.response_body.available is False
    assert record.response_body.unavailable_reason == "capture_failed"


async def test_oversized_request_body_is_capped_at_storage() -> None:
    bounds = NetworkBounds(body_artifact_max=4)
    bridge, page, session, recorder, _events = await _bridge(bounds=bounds)
    request = FakeRequest(method="POST", body=b"12345678")
    page.emit("request", request)
    await bridge.drain()

    record = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    ).records[0]
    assert record.request_bytes == 8
    assert record.request_body.data is None
    assert record.request_body.truncated is True
    assert record.request_body.unavailable_reason == "capture_cap"
    # The buffer Playwright already holds is read once and capped at storage;
    # Request.sizes() is never awaited on the request path (P2).
    assert request.body_reads == 1
    assert request._size_calls == 0


async def test_frame_metadata_is_validated_by_the_ingest_owner() -> None:
    """The adapter maps direction/opcode; ingest rejects anything else."""
    session, _recorder, _events, _service, writer = await _stack()
    writer.stream_open(session, IngestStream("conn"))
    with pytest.raises(PageHandError) as direction:
        writer.stream_frame(session, IngestFrame("conn", direction="sideways"))
    assert direction.value.code is ErrorCode.SCHEMA_INVALID
    with pytest.raises(PageHandError) as opcode:
        writer.stream_frame(session, IngestFrame("conn", opcode="gzip"))
    assert opcode.value.code is ErrorCode.SCHEMA_INVALID
    writer.stream_frame(session, IngestFrame("conn", direction="sent", opcode="binary"))


class CdpEmitter(Emitter):
    """The CDP surface the SSE source needs: on/remove_listener/send/detach."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[str] = []
        self.detached = 0

    async def send(self, method: str, params: dict[str, object] | None = None) -> dict[str, object]:
        self.sent.append(method)
        return {}

    async def detach(self) -> None:
        self.detached += 1


class CdpContext:
    def __init__(self) -> None:
        self.session = CdpEmitter()

    async def new_cdp_session(self, page: object) -> CdpEmitter:
        return self.session


@pytest.mark.parametrize("with_clock", [False, True])
async def test_sse_response_registers_from_headers_without_reading_the_body(
    with_clock: bool,
) -> None:
    """ADR 0068: an SSE response is registered before the body; a live body is never read."""
    session, recorder, _events, _service, writer = await _stack()
    page = Emitter()
    page.context = CdpContext()  # type: ignore[attr-defined]
    bridge = PlaywrightNetworkBridge(
        writer,
        session,
        SeqIdGenerator(),
        now_ms=(lambda: 7) if with_clock else None,
    )
    await bridge.attach(page)

    request = FakeRequest(url="https://app.test/events")
    page.emit("request", request)
    await bridge.drain()
    response = FakeResponse(
        request,
        headers=(("Content-Type", "text/event-stream"),),
        body=b"never-read",
    )
    page.emit("response", response)
    await bridge.drain()

    assert response.body_calls == 0  # a live stream has no bounded body
    record = recorder.query(
        session.session_id,
        compile_filter({}),
        limit=10,
        after_seq=0,
        network_seq=session.network_seq,
    ).records[0]
    assert record.mime_type == "text/event-stream"
    assert record.response_body.available is False
    assert record.response_body.unavailable_reason == "streaming"

    connection = writer._streams.list(session.session_id, kind="sse")[0]  # noqa: SLF001
    assert connection.kind == "sse"
    assert connection.capture == "unavailable"
    assert connection.capture_reason == "awaiting_correlation"
    assert page.context.session.sent == ["Network.enable"]  # type: ignore[attr-defined]
    stats = bridge.sse_stats
    assert stats["available"] is True
    assert stats["reason"] == "awaiting_correlation"
    assert stats["pending_records"] == 1
