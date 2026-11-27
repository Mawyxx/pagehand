"""M4 runtime metadata — T-911: ``page_meta(health)`` repeats the recorder.

Health is derived from ``NetworkService`` (the same owner ``page_net(stats)``
reads), so one live session makes the counters identical. The payload carries
integers, labels and a pointer only: no URL, header or body value can appear.
"""

from __future__ import annotations

import json

from pagehand.adapters.memory.streams import InMemoryStreamStore
from pagehand.application.events import EventService
from pagehand.application.network import NetworkService
from pagehand.application.network_ingest import (
    IngestRequest,
    IngestResponse,
    NetworkIngest,
)
from pagehand.application.session import Session, SessionRegistry
from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.network_page import JournalStats
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper, SeqIdGenerator
from tests.fakes.extractor import FakeExtractor
from tests.fakes.network import InMemoryNetworkRecorder, allocate, make_record

SECRET_URL = "https://app.test/checkout?token=SECRET123"


class Stack:
    def __init__(
        self,
        sessions: SessionRegistry,
        session: Session,
        recorder: InMemoryNetworkRecorder,
        ingest: NetworkIngest,
        service: NetworkService,
    ) -> None:
        self.sessions = sessions
        self.session = session
        self.recorder = recorder
        self.ingest = ingest
        self.service = service


async def _stack(*, ring_size: int = 2_000) -> Stack:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    bounds = NetworkBounds(ring_size=ring_size, ring_cap=ring_size)
    recorder = InMemoryNetworkRecorder(clock=clock, bounds=bounds)
    ingest = NetworkIngest(recorder, sessions, EventService(clock), InMemoryStreamStore())
    service = NetworkService(recorder, sessions, bounds=bounds)
    return Stack(sessions, session, recorder, ingest, service)


def _append(stack: Stack, request_id: str, *, url: str = SECRET_URL) -> None:
    stack.ingest.request_started(
        stack.session,
        IngestRequest(request_id=request_id, method="GET", url=url, resource_type="xhr"),
    )
    stack.ingest.response_received(
        stack.session,
        request_id,
        IngestResponse(status=200, mime_type="application/json"),
    )


# --------------------------------------------------------------------------- T-911
async def _app() -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(FakePage()),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def test_t911_health_repeats_page_net_stats_and_points_to_it() -> None:
    app = await _app()
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        session = app.sessions.get(session_id)
        for index in range(3):
            app.network_ingest.request_started(
                session,
                IngestRequest(
                    request_id=f"req_{index}",
                    method="GET",
                    url=SECRET_URL,
                    resource_type="xhr",
                ),
            )
            app.network_ingest.response_received(
                session,
                f"req_{index}",
                IngestResponse(status=200, mime_type="application/json"),
            )

        health = await app.tools.dispatch("page_meta", {"mode": "health"})
        stats = app.network.stats(session_id)
        assert health.ok is True and health.data is not None
        network = health.data["network"]
        assert network["ring_size"] == stats["ring_size"] == 3
        assert network["capacity"] == stats["capacity"]
        assert network["appended"] == stats["appended"] == 3
        assert network["evicted"] == stats["evicted"] == 0
        assert network["oldest_seq"] == stats["oldest_seq"]
        assert network["recording"] == stats["recording"] == "on"
        assert network["pointer"] == "page_net(action=stats)"
        # No value from a record leaks into the metadata view.
        assert "url" not in network and "body" not in network
        assert "SECRET123" not in json.dumps(health.data)
    finally:
        await app.close()


async def test_health_counts_eviction_from_the_same_ring() -> None:
    stack = await _stack(ring_size=2)
    for index in range(3):
        _append(stack, f"req_{index}")
    health = stack.service.health()
    stats = stack.service.stats(stack.session.session_id)
    assert health["ring_size"] == stats["ring_size"] == 2
    assert health["appended"] == stats["appended"] == 3
    assert health["evicted"] == stats["evicted"] == 1
    assert health["oldest_seq"] == stats["oldest_seq"]
    assert health["recording"] == "on"


async def test_health_aggregates_live_sessions_without_inventing_values() -> None:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    first = await sessions.open(profile_id="alpha")
    second = await sessions.open(profile_id="beta")
    recorder = InMemoryNetworkRecorder(clock=clock)
    ingest = NetworkIngest(recorder, sessions, EventService(clock), InMemoryStreamStore())
    service = NetworkService(recorder, sessions)

    for session, request_id in ((first, "req_a1"), (first, "req_a2"), (second, "req_b1")):
        ingest.request_started(
            session,
            IngestRequest(
                request_id=request_id,
                method="GET",
                url="https://app.test/x",
                resource_type="xhr",
            ),
        )
    health = service.health()
    assert health["sessions"] == 2
    assert health["ring_size"] == 3
    assert health["appended"] == 3
    assert health["oldest_seq"] == 1
    assert health["recording"] == "on"
    assert health["pointer"] == "page_net(action=stats)"


async def test_health_without_a_live_session_is_zeroed_and_honest() -> None:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    recorder = InMemoryNetworkRecorder(clock=clock)
    service = NetworkService(recorder, sessions)
    assert service.health() == {
        "sessions": 0,
        "ring_size": 0,
        "capacity": 0,
        "appended": 0,
        "evicted": 0,
        "oldest_seq": 0,
        "recording": "on",
        "pointer": "page_net(action=stats)",
    }


async def test_health_reports_a_degraded_recorder_label_without_values() -> None:
    stack = await _stack()
    _append(stack, "req_1")
    stack.recorder.stats = lambda session_id, *, network_seq: JournalStats(  # type: ignore[method-assign]
        ring_size=1,
        capacity=2,
        appended=1,
        evicted=0,
        known=1,
        oldest_seq=1,
        network_seq=network_seq,
        stored_bodies=0,
        disk_bytes=0,
        disk_path=None,
        recording="degraded",
    )
    health = stack.service.health()
    assert health["recording"] == "degraded"
    assert "url" not in health


async def test_direct_records_that_never_had_a_response_are_in_flight() -> None:
    stack = await _stack()
    stack.recorder.record(
        stack.session.session_id,
        make_record("req_open", status=None, url="https://app.test/pending"),
        seq=allocate(stack.session),
    )
    activity = stack.recorder.activity(stack.session.session_id)
    assert activity.in_flight == 1
    assert activity.last_change_ms == 1_000
    assert activity.ring_size == 1
