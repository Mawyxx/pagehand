"""M4 runtime links — T-866: the ws record and ``page_ws`` frames share one ring.

The record never stores a payload; ``record.frames`` is the stored-frame count of
the same connection ring ``page_ws(frames)`` pages. Clearing the journal is not
clearing the stream store, and an unlinked/missing record is honest (no crash,
no invented count).
"""

from __future__ import annotations

import pytest

from pagehand.adapters.memory.streams import InMemoryStreamStore
from pagehand.application.events import EventService
from pagehand.application.network import NetworkService
from pagehand.application.network_ingest import (
    IngestFrame,
    IngestRequest,
    IngestResponse,
    IngestStream,
    NetworkIngest,
)
from pagehand.application.network_stream_link import StreamLink
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.stream_transmit import TransmitterRegistry
from pagehand.application.streams import StreamService
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network import websocket_key
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator
from tests.fakes.network import InMemoryNetworkRecorder, allocate, make_record
from tests.fakes.streams import FakeTransmitter


class Stack:
    def __init__(
        self,
        session: Session,
        sessions: SessionRegistry,
        recorder: InMemoryNetworkRecorder,
        store: InMemoryStreamStore,
        ingest: NetworkIngest,
        network: NetworkService,
        streams: StreamService,
    ) -> None:
        self.session = session
        self.sessions = sessions
        self.recorder = recorder
        self.store = store
        self.ingest = ingest
        self.network = network
        self.streams = streams
        self.seen_frames = 0


async def _stack(*, ring_size: int = 2_000) -> Stack:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    bounds = NetworkBounds(ring_size=ring_size, ring_cap=ring_size)
    recorder = InMemoryNetworkRecorder(clock=clock, bounds=bounds)
    store = InMemoryStreamStore()
    link = StreamLink(store, recorder, sessions)
    ingest = NetworkIngest(
        recorder, sessions, EventService(clock), store, bounds=bounds, links=link
    )
    network = NetworkService(recorder, sessions, bounds=bounds)
    transmitters = TransmitterRegistry()
    transmitters.bind(session.session_id, FakeTransmitter())
    streams = StreamService(store, sessions, clock, links=link, transmitters=transmitters)
    return Stack(session, sessions, recorder, store, ingest, network, streams)


def _open(stack: Stack, connection_id: str = "c1", *, url: str = "wss://app.test/socket") -> None:
    stack.ingest.stream_open(
        stack.session,
        IngestStream(
            connection_id=connection_id,
            tab_id=stack.session.tab_id,
            kind="ws",
            url=url,
            opened_ms=1,
        ),
    )


def _frames(stack: Stack, count: int, connection_id: str = "c1") -> None:
    for _ in range(count):
        stack.seen_frames += 1
        stack.ingest.stream_frame(
            stack.session,
            IngestFrame(
                connection_id=connection_id,
                direction="received",
                opcode="text",
                size=2,
                at_ms=stack.seen_frames,
                payload=b"hi",
                uid=f"{connection_id}:{stack.seen_frames}",
            ),
        )


def _ws_record(stack: Stack, request_id: str = "req_ws") -> dict[str, object]:
    return stack.network.get(stack.session.session_id, request_id)


# --------------------------------------------------------------------------- T-866
async def test_t866_record_frames_equals_page_ws_frames_length() -> None:
    stack = await _stack()
    stack.ingest.request_started(
        stack.session,
        IngestRequest(
            request_id="req_ws",
            method="GET",
            url="wss://app.test/socket",
            resource_type="websocket",
        ),
    )
    _open(stack)
    _frames(stack, 18)

    listed = stack.network.list(stack.session.session_id, filters={"kind": "ws"})
    assert len(listed["records"]) == 1
    assert listed["records"][0]["frames"] == 18

    connections = stack.streams.connections(stack.session.session_id, kind="ws")
    assert connections["count"] == 1
    connection = connections["connections"][0]
    assert connection["frames"] == 18
    assert connection["total_frames"] == 18

    frames = stack.streams.frames(stack.session.session_id, "c1")
    assert frames["count"] == 18
    assert len(frames["frames"]) == 18
    assert frames["dropped"] == 0
    # The record stores the count, never the payloads.
    assert "payload" not in _ws_record(stack)


async def test_t866_a_local_send_keeps_the_one_count_in_step() -> None:
    """A page_ws send appends to the same ring, so both views stay equal."""
    stack = await _stack()
    stack.ingest.request_started(
        stack.session,
        IngestRequest(
            request_id="req_send",
            method="GET",
            url="wss://app.test/socket",
            resource_type="websocket",
        ),
    )
    _open(stack)
    _frames(stack, 18)

    sent = await stack.streams.send(stack.session.session_id, "c1", text="ping")
    assert sent["recorded"] is True and sent["transmitted"] is True

    record = _ws_record(stack, "req_send")
    connection = stack.streams.connections(stack.session.session_id, kind="ws")["connections"][0]
    frames = stack.streams.frames(stack.session.session_id, "c1")
    assert record["frames"] == 19
    assert connection["frames"] == 19
    assert frames["count"] == 19
    # The payload lives only in the ring; the record never carries it.
    assert "payload" not in record
    assert frames["frames"][-1]["payload"] == "ping"


async def test_clearing_the_journal_never_deletes_stored_frames() -> None:
    stack = await _stack()
    stack.ingest.request_started(
        stack.session,
        IngestRequest(
            request_id="req_ws",
            method="GET",
            url="wss://app.test/socket",
            resource_type="websocket",
        ),
    )
    _open(stack)
    _frames(stack, 5)

    cleared = stack.network.clear(stack.session.session_id)
    assert cleared["cleared"] == 1
    assert stack.network.list(stack.session.session_id)["records"] == []
    frames = stack.streams.frames(stack.session.session_id, "c1")
    assert frames["count"] == 5

    # A frame after the record is gone is still stored; the count is not
    # resurrected into a cleared journal (honest, no crash).
    _frames(stack, 1)
    assert stack.streams.frames(stack.session.session_id, "c1")["count"] == 6


async def test_a_connection_opened_before_the_handshake_still_links() -> None:
    stack = await _stack()
    _open(stack)
    _frames(stack, 3)
    stack.ingest.request_started(
        stack.session,
        IngestRequest(
            request_id="req_ws",
            method="GET",
            url="wss://app.test/socket",
            resource_type="websocket",
        ),
    )
    _frames(stack, 2)
    assert _ws_record(stack)["frames"] == 5


async def test_a_different_socket_url_is_not_linked() -> None:
    stack = await _stack()
    stack.ingest.request_started(
        stack.session,
        IngestRequest(
            request_id="req_ws",
            method="GET",
            url="wss://app.test/one",
            resource_type="websocket",
        ),
    )
    _open(stack, url="wss://app.test/two")
    _frames(stack, 4)
    assert _ws_record(stack)["frames"] == 0
    assert stack.streams.frames(stack.session.session_id, "c1")["count"] == 4


async def test_a_plain_http_record_never_gains_frames() -> None:
    stack = await _stack()
    stack.ingest.request_started(
        stack.session,
        IngestRequest(
            request_id="req_xhr",
            method="GET",
            url="https://app.test/api/items",
            resource_type="xhr",
        ),
    )
    _open(stack)
    _frames(stack, 3)
    assert _ws_record(stack, "req_xhr")["frames"] == 0


async def test_a_released_stream_store_leaves_the_record_untouched() -> None:
    stack = await _stack()
    stack.ingest.request_started(
        stack.session,
        IngestRequest(
            request_id="req_ws",
            method="GET",
            url="wss://app.test/socket",
            resource_type="websocket",
        ),
    )
    _open(stack)
    _frames(stack, 2)
    stack.store.release(stack.session.session_id)
    stack.ingest._links.sync(stack.session.session_id, "c1")  # noqa: SLF001
    assert _ws_record(stack)["frames"] == 2


# --------------------------------------------------------------------------- key
def test_websocket_key_maps_ws_schemes_and_keeps_other_urls() -> None:
    assert websocket_key("ws://app.test/socket") == "http://app.test/socket"
    assert websocket_key("wss://app.test/socket?a=1") == "https://app.test/socket?a=1"
    assert websocket_key("https://app.test/socket") == "https://app.test/socket"
    malformed = "http://[::1"
    assert websocket_key(malformed) == malformed


# --------------------------------------------------------------------------- validation
async def test_interception_marker_validation_is_named() -> None:
    stack = await _stack()
    session_id = stack.session.session_id
    stack.recorder.record(
        session_id,
        make_record("req_ok", intercepted="block", rule_id="r1"),
        seq=allocate(stack.session),
    )
    assert stack.recorder.get(session_id, "req_ok", network_seq=0).record is not None

    with pytest.raises(PageHandError) as missing_rule:
        stack.recorder.record(
            session_id,
            make_record("req_missing", intercepted="block"),
            seq=allocate(stack.session),
        )
    assert missing_rule.value.code is ErrorCode.SCHEMA_INVALID

    with pytest.raises(PageHandError) as empty_rule:
        stack.recorder.record(
            session_id,
            make_record("req_empty", intercepted="block", rule_id=""),
            seq=allocate(stack.session),
        )
    assert empty_rule.value.code is ErrorCode.SCHEMA_INVALID

    with pytest.raises(PageHandError) as orphan_rule:
        stack.recorder.record(
            session_id,
            make_record("req_orphan", rule_id="r1"),
            seq=allocate(stack.session),
        )
    assert orphan_rule.value.code is ErrorCode.SCHEMA_INVALID

    with pytest.raises(PageHandError) as too_long:
        stack.recorder.record(
            session_id,
            make_record("req_long", intercepted="block", rule_id="r" * 65),
            seq=allocate(stack.session),
        )
    assert too_long.value.code is ErrorCode.LIMIT_EXCEEDED


async def test_request_intercepted_rejects_invalid_arguments() -> None:
    stack = await _stack()
    request = IngestRequest(
        request_id="req_x", method="GET", url="https://app.test/x", resource_type="xhr"
    )
    with pytest.raises(PageHandError) as mode:
        stack.ingest.request_intercepted(stack.session, request, mode="allow", rule_id="r1")
    assert mode.value.code is ErrorCode.SCHEMA_INVALID

    with pytest.raises(PageHandError) as empty:
        stack.ingest.request_intercepted(stack.session, request, mode="block", rule_id="")
    assert empty.value.code is ErrorCode.SCHEMA_INVALID

    with pytest.raises(PageHandError) as long:
        stack.ingest.request_intercepted(stack.session, request, mode="block", rule_id="r" * 65)
    assert long.value.code is ErrorCode.LIMIT_EXCEEDED


async def test_request_intercepted_is_idempotent_and_updates_one_record() -> None:
    stack = await _stack()
    request = IngestRequest(
        request_id="req_x", method="GET", url="https://app.test/x", resource_type="xhr"
    )
    first = stack.ingest.request_intercepted(stack.session, request, mode="block", rule_id="r1")
    assert first is not None
    again = stack.ingest.request_intercepted(stack.session, request, mode="block", rule_id="r1")
    assert again is not None and again.seq == first.seq
    updated = stack.ingest.request_intercepted(stack.session, request, mode="fulfill", rule_id="r2")
    assert updated is not None
    assert updated.seq == first.seq
    rows = stack.network.list(stack.session.session_id)["records"]
    assert len(rows) == 1
    assert rows[0]["intercepted"] == "fulfill"
    assert rows[0]["rule_id"] == "r2"
    assert stack.session.network_seq == first.seq


async def test_request_intercepted_for_a_cleared_record_is_terminal() -> None:
    stack = await _stack()
    request = IngestRequest(
        request_id="req_gone", method="GET", url="https://app.test/gone", resource_type="xhr"
    )
    stack.ingest.request_started(stack.session, request)
    stack.network.clear(stack.session.session_id)
    assert (
        stack.ingest.request_intercepted(stack.session, request, mode="block", rule_id="r1") is None
    )
    assert stack.network.list(stack.session.session_id)["records"] == []


async def test_intercepted_mark_survives_a_response_update() -> None:
    stack = await _stack()
    request = IngestRequest(
        request_id="req_x", method="GET", url="https://app.test/x", resource_type="xhr"
    )
    stack.ingest.request_intercepted(stack.session, request, mode="header", rule_id="r1")
    stack.ingest.response_received(
        stack.session,
        "req_x",
        IngestResponse(status=200, mime_type="text/plain"),
    )
    record = stack.recorder.get(
        stack.session.session_id, "req_x", network_seq=stack.session.network_seq
    ).record
    assert record is not None
    assert record.intercepted == "header"
    assert record.rule_id == "r1"
    assert record.status == 200
