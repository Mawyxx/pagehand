"""M4 streams — locked slice T-851…T-865 plus T-901/T-902/T-905.

Each test drives the production owners from ``design/TDD-LOCK-M4.md`` section C
and G: ``InMemoryStreamStore`` (the one frame ring), ``StreamService`` (paging,
send/close, audit) and ``NetworkIngest`` (the adapter edge). There is no MCP
``page_ws`` in this slice, so the same service the future action calls is used
directly. Payloads are asserted complete and unmasked (ADR 0060); audit rows are
asserted metadata-only.
"""

from __future__ import annotations

import asyncio
import base64
import json

import pytest

from pagehand.adapters.memory.network import InMemoryNetworkRecorder
from pagehand.adapters.memory.streams import InMemoryStreamStore
from pagehand.application.audit import AuditLog
from pagehand.application.events import EventService
from pagehand.application.network import NetworkService
from pagehand.application.network_ingest import (
    IngestFrame,
    IngestRequest,
    IngestResponse,
    IngestStream,
    NetworkIngest,
)
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.stream_transmit import TransmitterRegistry
from pagehand.application.streams import StreamService
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network_ingest_types import is_sse_mime
from pagehand.domain.stream import StreamBounds, close_state
from pagehand.domain.stream_bounds import bounded_int, bounded_text, page_payload
from pagehand.ports.streams import TRANSPORT_OBSERVE
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator
from tests.fakes.streams import FakeTransmitter


async def _stack(
    *,
    bounds: StreamBounds | None = None,
    frame_limit: int | None = None,
    byte_limit: int | None = None,
) -> tuple[Session, SessionRegistry, FakeClock, InMemoryStreamStore, StreamService, AuditLog]:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    store = InMemoryStreamStore(bounds=bounds, frame_limit=frame_limit, byte_limit=byte_limit)
    audit = AuditLog()
    # ADR 0067: every write goes through the session's outbound edge first.
    transmitters = TransmitterRegistry()
    transmitters.bind(session.session_id, FakeTransmitter())
    service = StreamService(
        store,
        sessions,
        clock,
        audit=audit,
        bounds=bounds,
        transmitters=transmitters,
    )
    return session, sessions, clock, store, service, audit


def _open(
    store: InMemoryStreamStore,
    session: Session,
    connection_id: str,
    *,
    kind: str = "ws",
    tab_id: str | None = None,
    url: str = "wss://app.test/socket",
    capture: str = "available",
    capture_reason: str | None = None,
) -> None:
    store.open(
        session.session_id,
        connection_id,
        tab_id=tab_id or session.tab_id,
        kind=kind,
        url=url,
        opened_ms=1_000,
        capture=capture,
        capture_reason=capture_reason,
    )


def _append(
    store: InMemoryStreamStore,
    session: Session,
    connection_id: str,
    payload: bytes | None,
    *,
    direction: str = "received",
    opcode: str = "text",
    event: str | None = None,
    event_id: str | None = None,
    uid: str | None = None,
) -> None:
    store.append(
        session.session_id,
        connection_id,
        direction=direction,
        opcode=opcode,
        size=None if payload is None else len(payload),
        at_ms=1_000,
        payload=payload,
        event=event,
        event_id=event_id,
        uid=uid,
    )


async def _ingest_stack() -> tuple[
    Session,
    SessionRegistry,
    InMemoryStreamStore,
    NetworkIngest,
    InMemoryNetworkRecorder,
    NetworkService,
    StreamService,
]:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    recorder = InMemoryNetworkRecorder()
    events = EventService(clock)
    store = InMemoryStreamStore()
    ingest = NetworkIngest(recorder, sessions, events, store)
    network = NetworkService(recorder, sessions)
    service = StreamService(store, sessions, clock)
    return session, sessions, store, ingest, recorder, network, service


# --------------------------------------------------------------------------- T-851
async def test_t851_records_and_streams_have_independent_owners() -> None:
    session, _sessions, store, ingest, recorder, network, service = await _ingest_stack()
    ingest.request_started(
        session, IngestRequest("req_1", method="GET", url="https://app.test/api")
    )
    _open(store, session, "ws_1")
    _append(store, session, "ws_1", b"one")

    assert network.clear(session.session_id)["cleared"] == 1
    assert service.connections(session.session_id)["count"] == 1
    assert service.frames(session.session_id, "ws_1")["count"] == 1

    ingest.request_started(
        session, IngestRequest("req_2", method="GET", url="https://app.test/api/2")
    )
    store.release(session.session_id)
    assert network.list(session.session_id)["records"]
    assert recorder.stats(session.session_id, network_seq=session.network_seq).appended == 2


# --------------------------------------------------------------------------- T-854
async def test_t854_connections_lists_ws_and_sse_with_status_counts_and_reason() -> None:
    session, _sessions, _clock, store, service, _audit = await _stack()
    _open(store, session, "ws_1")
    for _ in range(18):
        _append(store, session, "ws_1", b"abc")
    _open(store, session, "ws_2")
    store.close(session.session_id, "ws_2", code=1_000, reason="done")
    _open(store, session, "sse_1", kind="sse")
    for index in range(1, 13):
        _append(
            store,
            session,
            "sse_1",
            b'{"n":1}',
            event="update",
            event_id=str(index),
        )

    listed = service.connections(session.session_id)
    assert listed["count"] == 3
    rows = {row["connection_id"]: row for row in listed["connections"]}
    assert rows["ws_1"]["status"] == 101 and rows["ws_1"]["closed"] is False
    assert rows["ws_1"]["frames"] == 18
    assert rows["ws_2"]["closed"] is True
    assert rows["ws_2"]["close_code"] == 1_000
    assert rows["ws_2"]["reason"] == "done"
    assert rows["sse_1"]["kind"] == "sse"
    assert rows["sse_1"]["status"] == 200
    assert rows["sse_1"]["events"] == 12
    assert rows["sse_1"]["last_event_id"] == "12"

    sse_only = service.connections(session.session_id, kind="sse")
    assert [row["connection_id"] for row in sse_only["connections"]] == ["sse_1"]
    later = service.connections(session.session_id, since_seq=rows["ws_1"]["seq"])
    assert {row["connection_id"] for row in later["connections"]} == {"ws_2", "sse_1"}


# --------------------------------------------------------------------------- T-855
async def test_t855_frames_return_unmasked_payload_in_order_by_default() -> None:
    session, _sessions, _clock, store, service, _audit = await _stack()
    _open(store, session, "ws_1")
    _append(store, session, "ws_1", b"token SECRET123", direction="received")
    _append(store, session, "ws_1", b"\x00\x01", direction="sent", opcode="binary")

    first = service.frames(session.session_id, "ws_1")
    assert first["count"] == 2
    assert first["frames"][0]["payload"] == "token SECRET123"
    assert first["frames"][0]["direction"] == "received"
    assert first["frames"][0]["opcode"] == "text"
    assert first["frames"][0]["bytes"] == 15
    assert first["frames"][0]["at_ms"] == 1_000
    assert first["frames"][1]["payload"] == "AAE="
    assert first["frames"][1]["payload_encoding"] == "base64"
    seqs = [row["seq"] for row in first["frames"]]
    assert seqs == sorted(seqs) and len(set(seqs)) == 2
    assert "***" not in json.dumps(first)

    later = service.frames(session.session_id, "ws_1", since_seq=seqs[0])
    assert [row["seq"] for row in later["frames"]] == [seqs[1]]

    metadata = service.frames(session.session_id, "ws_1", include_payload=False)
    assert metadata["frames"][0]["payload"] is None
    assert metadata["frames"][0]["payload_unavailable_reason"] == "payload_not_requested"


# --------------------------------------------------------------------------- T-856
async def test_t856_payload_pages_are_lossless_and_bounded() -> None:
    session, _sessions, _clock, store, service, _audit = await _stack()
    payload = b"A" * (200 * 1_024)
    _open(store, session, "ws_1")
    _append(store, session, "ws_1", payload)

    first = service.frames(session.session_id, "ws_1", payload_limit=65_536)["frames"][0]
    assert first["truncated"] is True
    assert first["next_payload_offset"] == 65_536
    assert len(first["payload"]) == 65_536

    chunks = [first["payload"]]
    offset = first["next_payload_offset"]
    while offset is not None:
        page = service.frames(
            session.session_id, "ws_1", payload_limit=65_536, payload_offset=offset
        )["frames"][0]
        chunks.append(page["payload"])
        offset = page["next_payload_offset"]
    assert "".join(chunks).encode() == payload

    final = service.frames(
        session.session_id, "ws_1", payload_limit=65_536, payload_offset=196_608
    )["frames"][0]
    assert final["truncated"] is False
    assert final["next_payload_offset"] is None

    with pytest.raises(PageHandError) as oversized:
        service.frames(session.session_id, "ws_1", payload_limit=600_000)
    assert oversized.value.code is ErrorCode.LIMIT_EXCEEDED
    assert oversized.value.details["max"] == 524_288

    with pytest.raises(PageHandError) as offset_error:
        service.frames(session.session_id, "ws_1", payload_offset=len(payload) + 1)
    assert offset_error.value.code is ErrorCode.SCHEMA_INVALID


# --------------------------------------------------------------------------- T-857
async def test_t857_sse_messages_are_readable_through_frames_and_cannot_be_sent() -> None:
    """T-857's readable half: the one store renders real SSE events (ADR 0068).

    The producer (CDP ``Network.eventSourceMessageReceived``) is exercised in
    ``test_m4_sse_cdp.py``; here the same store/ingest contract is asserted from
    the production writer seam, so the oracle is the exact event/id/data pair and
    the read-only rule rather than an engine detail.
    """
    session, _sessions, store, ingest, _recorder, network, service = await _ingest_stack()
    ingest.request_started(
        session,
        IngestRequest(request_id="sse_1", method="GET", url="https://app.test/events"),
    )
    ingest.response_received(
        session,
        "sse_1",
        IngestResponse(status=200, mime_type="text/event-stream; charset=utf-8"),
    )
    ingest.stream_capture(session, "sse_1", "available", None)
    ingest.stream_frame(
        session,
        IngestFrame(
            connection_id="sse_1",
            size=7,
            direction="received",
            opcode="text",
            payload=b'{"n":1}',
            at_ms=12,
            event="update",
            event_id="42",
            uid="sse:sse_1:1",
            wire="sse",
        ),
    )

    listed = service.connections(session.session_id, kind="sse")
    assert listed["count"] == 1
    connection = listed["connections"][0]
    assert connection["connection_id"] == "sse_1"
    assert connection["kind"] == "sse"
    assert connection["status"] == 200
    assert connection["capture"] == "available"
    assert connection["events"] == 1
    assert connection["last_event_id"] == "42"
    assert connection["total_frames"] == 1

    frames = service.frames(session.session_id, "sse_1")
    assert frames["capture"] == "available"
    assert frames["count"] == 1
    event = frames["frames"][0]
    assert event["wire"] == "sse"
    assert event["event"] == "update"
    assert event["id"] == "42"
    assert event["data_bytes"] == 7
    assert event["payload"] == '{"n":1}'
    assert frames["events"] == [{"seq": 1, "id": "42", "event": "update", "data_bytes": 7}]

    record = network.get(session.session_id, "sse_1")
    assert record["kind"] == "http"
    assert record["mime_type"] == "text/event-stream; charset=utf-8"

    with pytest.raises(PageHandError) as read_only:
        await service.send(session.session_id, "sse_1", text="x")
    assert read_only.value.code is ErrorCode.TOOL_ACTION_INVALID
    assert service.frames(session.session_id, "sse_1")["count"] == 1

    # A duplicate response callback cannot duplicate the connection.
    ingest.response_received(
        session,
        "sse_1",
        IngestResponse(status=200, mime_type="text/event-stream"),
    )
    assert service.connections(session.session_id, kind="sse")["count"] == 1

    # A non-SSE response never registers a stream.
    ingest.request_started(
        session,
        IngestRequest(request_id="html_1", method="GET", url="https://app.test/page"),
    )
    ingest.response_received(session, "html_1", IngestResponse(status=200, mime_type="text/html"))
    assert service.connections(session.session_id, kind="sse")["count"] == 1


async def test_t867_a_stream_without_a_producer_reports_unavailable_not_events() -> None:
    """T-867: with no CDP link the connection says why and never invents a frame."""
    session, _sessions, _store, ingest, _recorder, _network, service = await _ingest_stack()
    ingest.request_started(
        session,
        IngestRequest(request_id="sse_1", method="GET", url="https://app.test/events"),
    )
    ingest.response_received(
        session,
        "sse_1",
        IngestResponse(status=200, mime_type="text/event-stream"),
    )

    connection = service.connections(session.session_id, kind="sse")["connections"][0]
    assert connection["capture"] == "unavailable"
    assert connection["capture_reason"] == "no_event_source_producer"
    assert connection["frames"] == 0 and connection["events"] == 0
    frames = service.frames(session.session_id, "sse_1")
    assert frames["frames"] == [] and frames["events"] == []
    assert frames["capture_reason"] == "no_event_source_producer"


async def test_promoting_a_capture_is_an_sse_only_state_change() -> None:
    """A ws connection has no promotable capture and a closed one is terminal."""
    session, _sessions, _clock, store, service, _audit = await _stack()
    _open(store, session, "ws_1", kind="ws")
    with pytest.raises(PageHandError) as ws_error:
        store.promote_capture(session.session_id, "ws_1", "available")
    assert ws_error.value.code is ErrorCode.SCHEMA_INVALID
    _open(store, session, "sse_1", kind="sse")
    store.close(session.session_id, "sse_1", reason="stream_end")
    with pytest.raises(PageHandError) as closed:
        store.promote_capture(session.session_id, "sse_1", "available")
    assert closed.value.code is ErrorCode.NETWORK_STREAM_CLOSED
    assert service.connections(session.session_id, kind="sse")["count"] == 1


async def test_sse_mime_detection_is_case_insensitive_and_type_safe() -> None:
    assert is_sse_mime("text/event-stream") is True
    assert is_sse_mime("Text/Event-Stream; charset=utf-8") is True
    assert is_sse_mime("text/html") is False
    assert is_sse_mime(None) is False
    assert is_sse_mime(123) is False


async def test_sse_event_rows_expose_event_id_and_complete_data_when_available() -> None:
    """The one store renders SSE event fields; this is the shape M5 will feed."""
    session, _sessions, _clock, store, service, _audit = await _stack()
    _open(store, session, "sse_1", kind="sse", url="https://app.test/events")
    _append(
        store,
        session,
        "sse_1",
        b'{"n":1}',
        event="update",
        event_id="42",
    )

    frames = service.frames(session.session_id, "sse_1")
    frame = frames["frames"][0]
    assert frame["event"] == "update"
    assert frame["id"] == "42"
    assert frame["data_bytes"] == 7
    assert frame["payload"] == '{"n":1}'
    assert frames["events"] == [{"seq": 1, "id": "42", "event": "update", "data_bytes": 7}]

    with pytest.raises(PageHandError) as read_only:
        await service.send(session.session_id, "sse_1", text="x")
    assert read_only.value.code is ErrorCode.TOOL_ACTION_INVALID


# --------------------------------------------------------------------------- T-858
async def test_t858_frame_storage_is_bounded_and_reports_both_drop_causes() -> None:
    session, _sessions, _clock, store, service, _audit = await _stack(frame_limit=1_000)
    _open(store, session, "ws_1")
    for _ in range(1_001):
        _append(store, session, "ws_1", b"x")

    page = service.frames(session.session_id, "ws_1", limit=1_000)
    connection = service.connections(session.session_id)["connections"][0]
    assert connection["frames"] == 1_000
    assert connection["dropped"] == 1
    assert connection["oldest_seq"] == 2
    assert [row["seq"] for row in page["frames"]] == list(range(2, 1_002))
    assert page["truncated"] is True

    tight = await _stack(frame_limit=2, byte_limit=10)
    tight_session, _, _, tight_store, tight_service, _ = tight
    _open(tight_store, tight_session, "ws_tight")
    for payload in (b"1", b"1", b"2" * 20):
        _append(tight_store, tight_session, "ws_tight", payload)
    tight_page = tight_service.frames(tight_session.session_id, "ws_tight")
    assert tight_page["count"] == 1
    assert tight_page["dropped"] == 2
    assert tight_page["dropped_by_count"] == 1
    assert tight_page["dropped_by_bytes"] == 1
    assert tight_page["oldest_seq"] == 3


# --------------------------------------------------------------------------- T-859
async def test_t859_one_send_is_one_frame_and_one_audit_row() -> None:
    session, _sessions, _clock, store, service, audit = await _stack()
    _open(store, session, "ws_1")

    sent = await service.send(session.session_id, "ws_1", text="ping")

    assert sent["frame_seq"] == 1
    assert sent["bytes"] == 4
    frames = service.frames(session.session_id, "ws_1")["frames"]
    assert len(frames) == 1 and frames[0]["direction"] == "sent"
    rows = [row for row in audit.tail(20) if row["tool"] == "page_ws"]
    assert len(rows) == 1
    assert rows[0]["action"] == "send"
    assert rows[0]["target_id"] == "ws_1"
    assert rows[0]["mode"] == "text"
    assert rows[0]["count"] == 4
    # ADR 0067: the frame is forwarded before it is recorded; one frame, one row.
    assert sent["recorded"] is True
    assert sent["transmitted"] is True
    assert sent["socket_closed"] is False
    assert sent["delivery"] == "transmitted"
    assert sent["transport"] == "browser_route"
    assert "sent" not in sent


# --------------------------------------------------------------------------- T-860
async def test_t860_send_is_connection_bound_and_accepts_no_credentials() -> None:
    session, _sessions, _clock, store, service, _audit = await _stack()
    _open(store, session, "ws_1")
    _open(store, session, "ws_2")

    await service.send(session.session_id, "ws_1", text="x")

    assert service.frames(session.session_id, "ws_1")["count"] == 1
    assert service.frames(session.session_id, "ws_2")["count"] == 0
    with pytest.raises(TypeError):
        await service.send(
            session.session_id,
            "ws_1",
            text="y",
            headers={"authorization": "Bearer x"},  # type: ignore[call-arg]
        )
    assert service.frames(session.session_id, "ws_1")["count"] == 1


# --------------------------------------------------------------------------- T-861
async def test_t861_stream_ids_fail_closed_and_close_is_idempotent() -> None:
    session, _sessions, _clock, store, service, _audit = await _stack()
    with pytest.raises(PageHandError) as missing:
        service.frames(session.session_id, "missing")
    assert missing.value.code is ErrorCode.NETWORK_STREAM_NOT_FOUND
    with pytest.raises(PageHandError) as missing_send:
        await service.send(session.session_id, "missing", text="x")
    assert missing_send.value.code is ErrorCode.NETWORK_STREAM_NOT_FOUND
    with pytest.raises(PageHandError) as missing_close:
        await service.close(session.session_id, "missing")
    assert missing_close.value.code is ErrorCode.NETWORK_STREAM_NOT_FOUND

    _open(store, session, "ws_1")
    await service.close(session.session_id, "ws_1", code=1_000, reason="bye")
    with pytest.raises(PageHandError) as closed:
        await service.send(session.session_id, "ws_1", text="x")
    assert closed.value.code is ErrorCode.NETWORK_STREAM_CLOSED

    again = await service.close(session.session_id, "ws_1", code=1_000, reason="bye")
    assert again["already_closed"] is True
    assert again["socket_closed"] is False
    assert again["delivery"] == "socket_already_closed"
    assert again["code"] == 1_000 and again["reason"] == "bye"


# ------------------------------------------- F-003 reporting refusal (ADR 0067)
async def test_a_refused_transmit_result_records_no_frame_and_no_audit_row() -> None:
    """``accepted=False`` is a refusal even when the adapter does not raise.

    The store and the audit log are the oracle: a reporting transmitter that
    refuses the frame leaves the connection writable with zero frames and no
    ``page_ws`` row, and the named error tells closed from unavailable.
    """
    session, sessions, clock, store, _service, audit = await _stack()
    transmitters = TransmitterRegistry()
    refused = FakeTransmitter(accept=False)
    transmitters.bind(session.session_id, refused)
    service = StreamService(store, sessions, clock, audit=audit, transmitters=transmitters)
    _open(store, session, "ws_1")

    with pytest.raises(PageHandError) as closed:
        await service.send(session.session_id, "ws_1", text="ping")
    assert closed.value.code is ErrorCode.NETWORK_STREAM_CLOSED
    assert closed.value.details["cause"] == "transmit_refused"
    assert refused.attempts == 1 and refused.frames == []
    assert service.frames(session.session_id, "ws_1")["count"] == 0
    assert [row for row in audit.tail(20) if row["tool"] == "page_ws"] == []

    observing = FakeTransmitter(transport=TRANSPORT_OBSERVE, accept=False)
    transmitters.bind(session.session_id, observing)
    with pytest.raises(PageHandError) as unavailable:
        await service.send(session.session_id, "ws_1", text="ping")
    assert unavailable.value.code is ErrorCode.NETWORK_TRANSMIT_UNAVAILABLE
    assert unavailable.value.details["cause"] == "transmit_refused"
    assert observing.attempts == 1 and observing.frames == []
    assert service.frames(session.session_id, "ws_1")["count"] == 0
    assert [row for row in audit.tail(20) if row["tool"] == "page_ws"] == []

    # A refusing edge is not a close: the connection is still writable afterwards.
    assert store.get(session.session_id, "ws_1").closed is False


# ------------------------------------------------ F-004 one close audit row
async def test_a_second_close_is_already_closed_and_writes_no_second_audit_row() -> None:
    session, _sessions, _clock, store, service, audit = await _stack()
    _open(store, session, "ws_1")

    first = await service.close(session.session_id, "ws_1", code=1_000, reason="done")
    rows_after_first = [row for row in audit.tail(20) if row["tool"] == "page_ws"]
    assert first["already_closed"] is False
    assert first["socket_closed"] is True
    assert len(rows_after_first) == 1

    second = await service.close(session.session_id, "ws_1", code=1_000, reason="done")
    rows_after_second = [row for row in audit.tail(20) if row["tool"] == "page_ws"]
    assert second["already_closed"] is True
    assert second["socket_closed"] is False
    assert second["delivery"] == "socket_already_closed"
    assert len(rows_after_second) == len(rows_after_first) == 1
    assert [row["action"] for row in rows_after_second] == ["close"]
    assert store.get(session.session_id, "ws_1").closed is True


# -------------------------------------------- F-009 cross-session stream IDOR
async def test_a_session_cannot_send_or_close_another_sessions_connection() -> None:
    """Principal A ↛ B's connection: ``NETWORK_STREAM_NOT_FOUND``, no write.

    The store is session-partitioned, so a foreign id resolves before the
    transmitter or the audit writer is reached: no frame leaves the wire, the
    owner's connection stays open, and no ``page_ws`` row is written.
    """
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    owner = await sessions.open(profile_id="owner")
    stranger = await sessions.open(profile_id="stranger")
    assert owner.session_id != stranger.session_id
    store = InMemoryStreamStore()
    audit = AuditLog()
    transmitter = FakeTransmitter()
    transmitters = TransmitterRegistry()
    transmitters.bind(owner.session_id, transmitter)
    transmitters.bind(stranger.session_id, transmitter)
    service = StreamService(store, sessions, clock, audit=audit, transmitters=transmitters)
    _open(store, owner, "ws_owner")

    with pytest.raises(PageHandError) as foreign_send:
        await service.send(stranger.session_id, "ws_owner", text="stolen")
    assert foreign_send.value.code is ErrorCode.NETWORK_STREAM_NOT_FOUND
    with pytest.raises(PageHandError) as foreign_close:
        await service.close(stranger.session_id, "ws_owner", code=1_000, reason="stolen")
    assert foreign_close.value.code is ErrorCode.NETWORK_STREAM_NOT_FOUND

    assert transmitter.attempts == 0
    assert transmitter.frames == [] and transmitter.closes == []
    assert service.frames(owner.session_id, "ws_owner")["count"] == 0
    assert store.get(owner.session_id, "ws_owner").closed is False
    assert [row for row in audit.tail(20) if row["tool"] == "page_ws"] == []


# --------------------------------------------------------------------------- T-862
async def test_t862_close_records_code_and_reason_and_teardown_is_clean() -> None:
    session, _sessions, _clock, store, service, _audit = await _stack()
    _open(store, session, "ws_1")
    _open(store, session, "ws_2")

    closed = await service.close(session.session_id, "ws_1", code=1_000, reason="done")
    assert closed["closed"] is True
    assert closed["code"] == 1_000 and closed["reason"] == "done"
    assert closed["recorded"] is True
    assert closed["socket_closed"] is True
    assert closed["delivery"] == "socket_closed"
    assert closed["transport"] == "browser_route"
    assert service.connections(session.session_id)["connections"][0]["state"] == "closed"

    # The tombstone is terminal and the socket is gone: a later send is refused.
    with pytest.raises(PageHandError) as dead:
        await service.send(session.session_id, "ws_1", text="x")
    assert dead.value.code is ErrorCode.NETWORK_STREAM_CLOSED

    await service.close(session.session_id, "ws_2", reason="session_close")
    remaining = service.connections(session.session_id)["connections"][1]
    assert remaining["closed"] is True and remaining["reason"] == "session_close"

    store.release(session.session_id)
    assert store.list(session.session_id) == ()
    with pytest.raises(PageHandError) as gone:
        store.get(session.session_id, "ws_1")
    assert gone.value.code is ErrorCode.NETWORK_STREAM_NOT_FOUND


# --------------------------------------------------------------------------- T-863
async def test_t863_send_payload_is_bounded_and_base64_validated() -> None:
    session, _sessions, _clock, store, service, audit = await _stack()
    _open(store, session, "ws_1")

    with pytest.raises(PageHandError) as oversized:
        await service.send(session.session_id, "ws_1", text="x" * (513 * 1_024))
    assert oversized.value.code is ErrorCode.LIMIT_EXCEEDED
    assert oversized.value.details["max"] == 524_288

    with pytest.raises(PageHandError) as bad_base64:
        await service.send(session.session_id, "ws_1", base64_value="!!!!")
    assert bad_base64.value.code is ErrorCode.SCHEMA_INVALID

    with pytest.raises(PageHandError) as both:
        await service.send(session.session_id, "ws_1", text="a", base64_value="YQ==")
    assert both.value.code is ErrorCode.TOOL_ACTION_INVALID

    with pytest.raises(PageHandError) as neither:
        await service.send(session.session_id, "ws_1")
    assert neither.value.code is ErrorCode.TOOL_ACTION_INVALID

    assert service.frames(session.session_id, "ws_1")["count"] == 0
    assert [row for row in audit.tail(20) if row["tool"] == "page_ws"] == []

    encoded = base64.b64encode(b"\x00\x01").decode("ascii")
    await service.send(session.session_id, "ws_1", base64_value=encoded)
    frame = service.frames(session.session_id, "ws_1")["frames"][0]
    assert frame["opcode"] == "binary"
    assert frame["payload_encoding"] == "base64"
    assert frame["payload"] == encoded


# --------------------------------------------------------------------------- T-864
async def test_t864_send_and_close_audit_are_value_free() -> None:
    session, _sessions, _clock, store, service, audit = await _stack()
    _open(store, session, "ws_1")

    await service.send(session.session_id, "ws_1", text="SECRET123")
    await service.close(session.session_id, "ws_1", code=1_000, reason="done")

    rows = [row for row in audit.tail(20) if row["tool"] == "page_ws"]
    assert [row["action"] for row in rows] == ["send", "close"]
    assert rows[0]["target_id"] == "ws_1"
    assert rows[0]["mode"] == "text"
    assert rows[0]["count"] == 9
    assert rows[1]["target_id"] == "ws_1"
    assert rows[1]["code"] == 1_000
    assert rows[1]["reason_chars"] == 4
    dump = json.dumps(rows)
    assert "SECRET123" not in dump
    assert "done" not in dump


# --------------------------------------------------------------------------- T-865
async def test_t865_parallel_sends_serialize_with_distinct_order() -> None:
    session, _sessions, _clock, store, service, audit = await _stack()
    _open(store, session, "ws_1")

    results = await asyncio.gather(
        *[service.send(session.session_id, "ws_1", text=f"message-{index}") for index in range(10)]
    )

    seqs = sorted(int(item["frame_seq"]) for item in results)
    assert seqs == list(range(1, 11))
    frames = service.frames(session.session_id, "ws_1")["frames"]
    assert len(frames) == 10
    assert {row["payload"] for row in frames} == {f"message-{index}" for index in range(10)}
    assert len([row for row in audit.tail(20) if row["action"] == "send"]) == 10


# --------------------------------------------------------------------------- T-901
async def test_t901_two_tabs_share_one_connection_sequence_and_clear_isolation() -> None:
    session, sessions, store, ingest, _recorder, network, service = await _ingest_stack()
    ingest.stream_open(session, IngestStream("ws_t1", tab_id="t_1", url="wss://app.test/one"))
    ingest.stream_open(session, IngestStream("ws_t2", tab_id="t_2", url="wss://app.test/two"))
    ingest.stream_frame(session, IngestFrame("ws_t1", size=1))
    ingest.stream_frame(session, IngestFrame("ws_t2", size=1))

    rows = service.connections(session.session_id)["connections"]
    assert [row["seq"] for row in rows] == [1, 2]
    assert [row["last_seq"] for row in rows] == [1, 1]
    later = service.connections(session.session_id, since_seq=1)
    assert [row["connection_id"] for row in later["connections"]] == ["ws_t2"]

    ingest.request_started(
        session, IngestRequest("req_a", method="GET", url="https://app.test/a", tab_id="t_1")
    )
    ingest.request_started(
        session, IngestRequest("req_b", method="GET", url="https://app.test/b", tab_id="t_2")
    )
    assert network.clear(session.session_id, tab_id="t_1")["cleared"] == 1
    assert service.connections(session.session_id)["count"] == 2
    assert len(network.list(session.session_id)["records"]) == 1
    assert sessions.get(session.session_id) is session


# --------------------------------------------------------------------------- T-902
async def test_t902_tab_crash_closes_the_stream_and_send_fails_fast() -> None:
    session, _sessions, store, ingest, _recorder, network, service = await _ingest_stack()
    ingest.request_started(
        session, IngestRequest("req_before_crash", method="GET", url="https://app.test/keep")
    )
    opened = ingest.stream_open(session, IngestStream("ws_1", url="wss://app.test/socket"))
    assert opened["closed"] is False

    closed = ingest.stream_close(session, "ws_1", "tab_crashed")
    assert closed["closed"] is True and closed["reason"] == "tab_crashed"
    with pytest.raises(PageHandError) as dead:
        await service.send(session.session_id, "ws_1", text="x")
    assert dead.value.code is ErrorCode.NETWORK_STREAM_CLOSED
    with pytest.raises(PageHandError) as late_frame:
        ingest.stream_frame(session, IngestFrame("ws_1"))
    assert late_frame.value.code is ErrorCode.NETWORK_STREAM_CLOSED
    assert network.list(session.session_id)["records"][0]["request_id"] == "req_before_crash"
    assert service.frames(session.session_id, "ws_1")["closed"] is True


# --------------------------------------------------------------------------- T-905
async def test_t905_frame_cap_and_paging_stay_bounded_at_5000() -> None:
    session, _sessions, _clock, store, service, _audit = await _stack(frame_limit=5_000)
    _open(store, session, "ws_1")
    for _ in range(5_000):
        _append(store, session, "ws_1", b"x" * 1_024)

    connection = service.connections(session.session_id)["connections"][0]
    assert connection["frames"] == 5_000
    assert connection["dropped"] == 0

    seen = 0
    cursor = 0
    while True:
        page = service.frames(session.session_id, "ws_1", since_seq=cursor, limit=1_000)
        if not page["frames"]:
            break
        seen += page["count"]
        cursor = page["next_since_seq"]
    assert seen == 5_000

    _append(store, session, "ws_1", b"x" * 1_024)
    bounded = service.connections(session.session_id)["connections"][0]
    assert bounded["frames"] == 5_000 and bounded["dropped"] == 1
    assert bounded["oldest_seq"] == 2


# --------------------------------------------------------------------------- T-868
async def test_t868_duplicate_frame_uid_is_stored_once() -> None:
    session, _sessions, _clock, store, service, _audit = await _stack()
    _open(store, session, "ws_1")
    _append(store, session, "ws_1", b"same", uid="frame-1")
    _append(store, session, "ws_1", b"same", uid="frame-1")

    listed = service.frames(session.session_id, "ws_1")
    assert listed["count"] == 1
    assert listed["dropped"] == 0
    assert listed["frames"][0]["seq"] == 1
    assert service.connections(session.session_id)["connections"][0]["last_seq"] == 1


# --------------------------------------------------------------------------- T-867
async def test_stream_capture_unavailable_is_reported_not_fabricated() -> None:
    session, _sessions, _clock, store, service, _audit = await _stack()
    _open(
        store,
        session,
        "sse_1",
        kind="sse",
        capture="unavailable",
        capture_reason="engine has no eventSourceMessageReceived",
    )

    listed = service.connections(session.session_id, kind="sse")["connections"][0]
    assert listed["capture"] == "unavailable"
    assert listed["capture_reason"] == "engine has no eventSourceMessageReceived"
    frames = service.frames(session.session_id, "sse_1")
    assert frames["frames"] == []
    assert frames["events"] == []
    assert frames["capture"] == "unavailable"
    assert frames["capture_reason"] == "engine has no eventSourceMessageReceived"


# --------------------------------------------------------------------------- release
async def test_release_drops_every_connection_tombstone_and_frame() -> None:
    session, _sessions, _clock, store, service, _audit = await _stack()
    for index in range(130):
        _open(store, session, f"ws_{index}")
        _append(store, session, f"ws_{index}", b"x")
        store.close(session.session_id, f"ws_{index}", reason="remote_close")

    assert len(store.list(session.session_id)) == 128
    assert service.connections(session.session_id)["count"] == 128

    store.release(session.session_id)

    assert store.list(session.session_id) == ()
    with pytest.raises(PageHandError) as missing:
        service.frames(session.session_id, "ws_129")
    assert missing.value.code is ErrorCode.NETWORK_STREAM_NOT_FOUND


# --------------------------------------------------------------------------- bounds
async def test_store_rejects_bad_stream_contracts() -> None:
    session, _sessions, _clock, store, service, _audit = await _stack()
    with pytest.raises(PageHandError) as bad_session:
        store.open("", "c", tab_id="t", kind="ws", url="", opened_ms=0)
    assert bad_session.value.code is ErrorCode.SCHEMA_INVALID
    with pytest.raises(PageHandError) as bad_kind:
        _open(store, session, "c", kind="http")
    assert bad_kind.value.code is ErrorCode.SCHEMA_INVALID
    with pytest.raises(PageHandError) as bad_capture:
        _open(store, session, "c", capture="fabricated")
    assert bad_capture.value.code is ErrorCode.SCHEMA_INVALID
    with pytest.raises(PageHandError) as bad_list_kind:
        service.connections(session.session_id, kind="pigeon")
    assert bad_list_kind.value.code is ErrorCode.SCHEMA_INVALID

    _open(store, session, "ws_1")
    for kwargs, code in (
        ({"direction": "sideways"}, ErrorCode.SCHEMA_INVALID),
        ({"direction": "received", "opcode": "gzip"}, ErrorCode.SCHEMA_INVALID),
        ({"direction": "received", "at_ms": -1}, ErrorCode.LIMIT_EXCEEDED),
        ({"direction": "received", "payload": "not-bytes"}, ErrorCode.SCHEMA_INVALID),
    ):
        options: dict[str, object] = {
            "direction": "received",
            "opcode": "text",
            "size": 1,
            "at_ms": 0,
            "payload": None,
        }
        options.update(kwargs)
        with pytest.raises(PageHandError) as rejected:
            store.append(session.session_id, "ws_1", **options)  # type: ignore[arg-type]
        assert rejected.value.code is code, kwargs

    with pytest.raises(PageHandError) as bad_since:
        service.frames(session.session_id, "ws_1", since_seq=-1)
    assert bad_since.value.code is ErrorCode.LIMIT_EXCEEDED


async def test_connection_cap_rejects_a_new_live_stream() -> None:
    session, _sessions, _clock, store, _service, _audit = await _stack(
        bounds=StreamBounds(connections=2)
    )
    _open(store, session, "ws_1")
    _open(store, session, "ws_2")
    with pytest.raises(PageHandError) as capped:
        _open(store, session, "ws_3")
    assert capped.value.code is ErrorCode.LIMIT_EXCEEDED
    assert capped.value.details["max"] == 2

    store.close(session.session_id, "ws_1", reason="remote_close")
    _open(store, session, "ws_3")
    ids = {row.connection_id for row in store.list(session.session_id)}
    assert ids == {"ws_2", "ws_3"}


async def test_close_code_reason_and_send_opcode_are_bounded() -> None:
    session, _sessions, _clock, store, service, _audit = await _stack()
    _open(store, session, "ws_1")
    for code in (999, 5_000):
        with pytest.raises(PageHandError) as bad_code:
            await service.close(session.session_id, "ws_1", code=code)
        assert bad_code.value.code is ErrorCode.LIMIT_EXCEEDED
    with pytest.raises(PageHandError) as long_reason:
        await service.close(session.session_id, "ws_1", reason="r" * 513)
    assert long_reason.value.code is ErrorCode.LIMIT_EXCEEDED
    with pytest.raises(PageHandError) as bad_opcode:
        await service.send(session.session_id, "ws_1", text="x", opcode="gzip")
    assert bad_opcode.value.code is ErrorCode.SCHEMA_INVALID
    with pytest.raises(PageHandError) as bad_text:
        await service.send(session.session_id, "ws_1", text=123)  # type: ignore[arg-type]
    assert bad_text.value.code is ErrorCode.SCHEMA_INVALID
    with pytest.raises(PageHandError) as bad_base64_type:
        await service.send(session.session_id, "ws_1", base64_value=123)  # type: ignore[arg-type]
    assert bad_base64_type.value.code is ErrorCode.SCHEMA_INVALID
    with pytest.raises(PageHandError) as long_base64:
        await service.send(session.session_id, "ws_1", base64_value="A" * 700_000)
    assert long_base64.value.code is ErrorCode.LIMIT_EXCEEDED

    explicit = await service.send(session.session_id, "ws_1", text="x", opcode="binary")
    assert explicit["opcode"] == "binary"
    closed = await service.close(session.session_id, "ws_1", code=4_999, reason="ok")
    assert closed["code"] == 4_999 and closed["reason"] == "ok"


async def test_service_without_audit_still_sends_and_closes() -> None:
    session, sessions, clock, store, _service, _audit = await _stack()
    transmitters = TransmitterRegistry()
    transmitters.bind(session.session_id, FakeTransmitter())
    service = StreamService(store, sessions, clock, transmitters=transmitters)
    _open(store, session, "ws_1")
    assert (await service.send(session.session_id, "ws_1", text="x"))["frame_seq"] == 1
    closed = await service.close(session.session_id, "ws_1")
    assert closed["closed"] is True


async def test_stored_payload_above_the_cap_is_truncated_honestly() -> None:
    session, _sessions, _clock, store, service, _audit = await _stack()
    _open(store, session, "ws_1")
    _append(store, session, "ws_1", b"z" * 600_000)

    frame = service.frames(session.session_id, "ws_1", payload_limit=524_288)["frames"][0]
    assert frame["payload_truncated"] is True
    assert frame["payload_total_bytes"] == 600_000
    assert len(frame["payload"]) == 524_288
    assert frame["next_payload_offset"] is None


async def test_text_page_splitting_a_multibyte_character_falls_back_to_base64() -> None:
    session, _sessions, _clock, store, service, _audit = await _stack()
    _open(store, session, "ws_1")
    payload = "é".encode()
    _append(store, session, "ws_1", payload)

    first = service.frames(session.session_id, "ws_1", payload_limit=1)["frames"][0]
    assert first["payload_encoding"] == "base64"
    assert first["truncated"] is True and first["next_payload_offset"] == 1
    second = service.frames(session.session_id, "ws_1", payload_limit=1, payload_offset=1)[
        "frames"
    ][0]
    rebuilt = base64.b64decode(first["payload"]) + base64.b64decode(second["payload"])
    assert rebuilt == payload


# --------------------------------------------------------------------------- helpers
async def test_store_append_and_frames_reject_an_unknown_session() -> None:
    _session, _sessions, _clock, store, _service, _audit = await _stack()
    with pytest.raises(PageHandError) as append_missing:
        store.append(
            "s_missing",
            "ws_1",
            direction="received",
            opcode="text",
            size=1,
            at_ms=0,
        )
    assert append_missing.value.code is ErrorCode.NETWORK_STREAM_NOT_FOUND
    with pytest.raises(PageHandError) as frames_missing:
        store.frames("s_missing", "ws_1")
    assert frames_missing.value.code is ErrorCode.NETWORK_STREAM_NOT_FOUND
    assert store.list("s_missing") == ()

    session, _sessions, _clock, store, _service, _audit = await _stack()
    with pytest.raises(PageHandError) as missing_connection:
        store.append(
            session.session_id,
            "ws_missing",
            direction="received",
            opcode="text",
            size=1,
            at_ms=0,
        )
    assert missing_connection.value.code is ErrorCode.NETWORK_STREAM_NOT_FOUND


async def test_store_close_and_append_reject_a_missing_or_closed_connection() -> None:
    session, _sessions, _clock, store, _service, _audit = await _stack()
    with pytest.raises(PageHandError) as missing_session:
        store.close("s_missing", "ws_1")
    assert missing_session.value.code is ErrorCode.NETWORK_STREAM_NOT_FOUND

    _open(store, session, "ws_1")
    store.close(session.session_id, "ws_1", code=1_000, reason="done")
    with pytest.raises(PageHandError) as closed_frame:
        store.append(
            session.session_id,
            "ws_1",
            direction="received",
            opcode="text",
            size=1,
            at_ms=0,
        )
    assert closed_frame.value.code is ErrorCode.NETWORK_STREAM_CLOSED


async def test_close_state_is_idempotent_and_immediate() -> None:
    session, _sessions, _clock, store, _service, _audit = await _stack()
    _open(store, session, "ws_1")
    connection = store.get(session.session_id, "ws_1")
    closed = close_state(connection, code=1_000, reason="done")
    assert closed.closed is True and closed.close_code == 1_000
    assert close_state(closed) is closed


async def test_uid_memory_is_bounded_by_the_ring_capacity() -> None:
    session, _sessions, _clock, store, service, _audit = await _stack(frame_limit=1)
    _open(store, session, "ws_1")
    _append(store, session, "ws_1", b"a", uid="uid-a")
    _append(store, session, "ws_1", b"b", uid="uid-b")
    _append(store, session, "ws_1", b"a", uid="uid-a")

    listed = service.frames(session.session_id, "ws_1")
    assert listed["frames"][0]["seq"] == 3
    assert listed["dropped"] == 2


async def test_bounds_checks_reject_non_values() -> None:
    limits = StreamBounds()
    assert limits.check_reason(None) is None
    with pytest.raises(PageHandError) as bad_reason:
        limits.check_reason(1)  # type: ignore[arg-type]
    assert bad_reason.value.code is ErrorCode.SCHEMA_INVALID
    with pytest.raises(PageHandError) as boolean_int:
        bounded_int("value", True, 0, 10)
    assert boolean_int.value.code is ErrorCode.SCHEMA_INVALID
    with pytest.raises(PageHandError) as long_text:
        bounded_text("value", "abc", 2)
    assert long_text.value.code is ErrorCode.LIMIT_EXCEEDED
    with pytest.raises(PageHandError) as bad_offset:
        page_payload(b"abc", payload_offset=-1)  # type: ignore[arg-type]
    assert bad_offset.value.code is ErrorCode.SCHEMA_INVALID
