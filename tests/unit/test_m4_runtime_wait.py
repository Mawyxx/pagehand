"""M4 runtime wait — T-889: ``network_idle``/``response`` read one recorder.

A response wait polls the journal with the one filter owner and returns the
matching record; an idle wait reads the recorder's in-flight/quiet data rather
than Playwright's heuristic. Every read is non-consuming: the record count is
unchanged by waiting (no second buffer), and a timeout names the last
``network_seq``.
"""

from __future__ import annotations

from typing import Any

import pytest

from pagehand.adapters.memory.streams import InMemoryStreamStore
from pagehand.application.events import EventService
from pagehand.application.network import NetworkService
from pagehand.application.network_ingest import (
    IngestRequest,
    IngestResponse,
    NetworkIngest,
)
from pagehand.application.network_wait import NetworkWait
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.wait import WaitService
from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.bounds import Bounds, NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper, SeqIdGenerator
from tests.fakes.extractor import FakeExtractor
from tests.fakes.network import InMemoryNetworkRecorder


class HookSleeper:
    """Fake sleeper that fires one journal mutation at a chosen poll."""

    def __init__(self, inner: FakeSleeper, after: int, action: Any) -> None:
        self._inner = inner
        self._after = after
        self._action = action
        self.calls = 0

    async def sleep_ms(self, ms: int) -> None:
        self.calls += 1
        await self._inner.sleep_ms(ms)
        if self.calls == self._after:
            self._action()


class Stack:
    def __init__(
        self,
        session: Session,
        sessions: SessionRegistry,
        clock: FakeClock,
        sleeper: FakeSleeper,
        recorder: InMemoryNetworkRecorder,
        ingest: NetworkIngest,
        service: NetworkService,
    ) -> None:
        self.session = session
        self.sessions = sessions
        self.clock = clock
        self.sleeper = sleeper
        self.recorder = recorder
        self.ingest = ingest
        self.service = service


async def _stack(sleeper: Any = None) -> tuple[Stack, WaitService, NetworkWait]:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    recorder = InMemoryNetworkRecorder(clock=clock, bounds=NetworkBounds())
    ingest = NetworkIngest(recorder, sessions, EventService(clock), InMemoryStreamStore())
    service = NetworkService(recorder, sessions)
    resolved_sleeper = sleeper or FakeSleeper(clock)
    network = NetworkWait(
        recorder, sessions, clock, resolved_sleeper, bounds=Bounds(), network_bounds=NetworkBounds()
    )
    waits = WaitService(clock, resolved_sleeper, Bounds(), network=network)
    return (
        Stack(session, sessions, clock, resolved_sleeper, recorder, ingest, service),
        waits,
        network,
    )


def _request(request_id: str, **overrides: object) -> IngestRequest:
    fields: dict[str, object] = {
        "method": "GET",
        "url": "https://app.test/api/items",
        "resource_type": "xhr",
    }
    fields.update(overrides)
    return IngestRequest(request_id=request_id, **fields)  # type: ignore[arg-type]


def _response(status: int = 200) -> IngestResponse:
    return IngestResponse(status=status, mime_type="application/json")


def _add(
    stack: Stack,
    request_id: str,
    *,
    status: int | None = 200,
    **overrides: object,
) -> None:
    stack.ingest.request_started(stack.session, _request(request_id, **overrides))
    if status is not None:
        stack.ingest.response_received(stack.session, request_id, _response(status))


# --------------------------------------------------------------------------- response
async def test_response_wait_returns_the_matching_request_id_and_status() -> None:
    stack, waits, _ = await _stack()
    _add(stack, "req_noise", url="https://app.test/static/app.js", resource_type="script")
    _add(stack, "req_hit", status=201, method="POST", url="https://app.test/api/items")

    result = await waits.wait(
        stack.session,
        "response",
        1_000,
        filters={"method": "POST", "status": "2xx"},
        since_seq=0,
    )
    assert result["condition"] == "response"
    assert result["request_id"] == "req_hit"
    assert result["status"] == 201
    assert result["network_seq"] == stack.session.network_seq
    assert result["matched"] is True
    # Waiting is a read: the journal keeps exactly the two facts.
    assert len(stack.service.list(stack.session.session_id)["records"]) == 2


async def test_response_wait_polls_until_a_later_callback_appears() -> None:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    recorder = InMemoryNetworkRecorder(clock=clock, bounds=NetworkBounds())
    ingest = NetworkIngest(recorder, sessions, EventService(clock), InMemoryStreamStore())

    def arrive() -> None:
        ingest.request_started(
            session,
            _request("req_late", method="GET", url="https://app.test/api/late"),
        )
        ingest.response_received(session, "req_late", _response(202))

    sleeper = HookSleeper(FakeSleeper(clock), after=3, action=arrive)
    network = NetworkWait(recorder, sessions, clock, sleeper, bounds=Bounds())
    waits = WaitService(clock, sleeper, Bounds(), network=network)

    result = await waits.wait(session, "response", 2_000, filters={"url_glob": "*/api/late"})
    assert result["request_id"] == "req_late"
    assert result["status"] == 202
    assert sleeper.calls == 3


async def test_response_wait_ignores_a_request_that_has_no_response_yet() -> None:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    recorder = InMemoryNetworkRecorder(clock=clock, bounds=NetworkBounds())
    ingest = NetworkIngest(recorder, sessions, EventService(clock), InMemoryStreamStore())

    def start() -> None:
        ingest.request_started(session, _request("req_pending", url="https://app.test/api/slow"))

    def answer() -> None:
        ingest.response_received(session, "req_pending", _response(200))

    steps = {1: start, 2: answer}

    class StepSleeper:
        def __init__(self) -> None:
            self.calls = 0

        async def sleep_ms(self, ms: int) -> None:
            self.calls += 1
            action = steps.get(self.calls)
            if action is not None:
                action()
            clock.advance(ms)

    sleeper = StepSleeper()
    network = NetworkWait(recorder, sessions, clock, sleeper, bounds=Bounds())
    waits = WaitService(clock, sleeper, Bounds(), network=network)
    result = await waits.wait(session, "response", 2_000, filters={"url_glob": "*/api/slow"})
    assert result["request_id"] == "req_pending"
    assert result["status"] == 200
    # The request existed without a status at the first poll; the wait returned
    # only after the response landed on that same record.
    assert sleeper.calls == 2


async def test_response_wait_timeout_names_the_last_network_seq() -> None:
    stack, waits, _ = await _stack()
    _add(stack, "req_old", url="https://app.test/api/old")
    last = stack.session.network_seq

    with pytest.raises(PageHandError) as raised:
        await waits.wait(stack.session, "response", 100, filters={"url_glob": "*/never"})
    error = raised.value
    assert error.code is ErrorCode.WAIT_TIMEOUT
    assert error.details["condition"] == "response"
    assert error.details["timeout_ms"] == 100
    assert error.details["network_seq"] == last


async def test_response_since_seq_is_exclusive() -> None:
    stack, waits, _ = await _stack()
    _add(stack, "req_old", url="https://app.test/api/old")
    last = stack.session.network_seq

    with pytest.raises(PageHandError) as raised:
        await waits.wait(
            stack.session,
            "response",
            100,
            filters={"url_glob": "*/api/old"},
            since_seq=last,
        )
    assert raised.value.code is ErrorCode.WAIT_TIMEOUT


async def test_response_wait_default_cursor_ignores_history() -> None:
    stack, waits, _ = await _stack()
    _add(stack, "req_old", url="https://app.test/api/items")

    with pytest.raises(PageHandError) as raised:
        await waits.wait(stack.session, "response", 150, filters={"url_glob": "*/api/items"})
    assert raised.value.code is ErrorCode.WAIT_TIMEOUT


async def test_second_response_wait_does_not_replay_the_first_answer() -> None:
    stack, waits, _ = await _stack()
    cursor = stack.session.network_seq
    _add(stack, "req_one", url="https://app.test/api/one")

    first = await waits.wait(
        stack.session,
        "response",
        1_000,
        filters={"url_glob": "*/api/one"},
        since_seq=cursor,
    )
    assert first["request_id"] == "req_one"

    with pytest.raises(PageHandError) as raised:
        await waits.wait(stack.session, "response", 150)
    assert raised.value.code is ErrorCode.WAIT_TIMEOUT


async def test_response_requires_the_recorder_when_no_network_wait_is_wired() -> None:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    waits = WaitService(clock, FakeSleeper(clock), Bounds())
    with pytest.raises(PageHandError) as raised:
        await waits.wait(session, "response", 100)
    assert raised.value.code is ErrorCode.TOOL_ACTION_INVALID


# --------------------------------------------------------------------------- idle
async def test_network_idle_returns_immediately_for_an_empty_journal() -> None:
    stack, waits, _ = await _stack()
    result = await waits.wait(stack.session, "network_idle", 1_000)
    assert result["in_flight"] == 0
    assert result["quiet_ms"] == Bounds().quiet_ms
    assert result["network_seq"] == 0


async def test_network_idle_waits_for_the_in_flight_record_to_close_and_settle() -> None:
    stack, _, _ = await _stack()
    stack.ingest.request_started(stack.session, _request("req_pending"))
    assert stack.recorder.activity(stack.session.session_id).in_flight == 1

    def close() -> None:
        stack.ingest.response_received(stack.session, "req_pending", _response(204))

    sleeper = HookSleeper(FakeSleeper(stack.clock), after=2, action=close)
    network = NetworkWait(stack.recorder, stack.sessions, stack.clock, sleeper, bounds=Bounds())
    waits = WaitService(stack.clock, sleeper, Bounds(), network=network)
    result = await waits.wait(stack.session, "network_idle", 3_000, quiet_ms=100)
    assert result["in_flight"] == 0
    assert result["quiet_ms"] == 100
    assert sleeper.calls >= 4  # two polls before closure + quiet window
    assert stack.recorder.activity(stack.session.session_id).in_flight == 0


async def test_network_idle_timeout_reports_the_in_flight_count() -> None:
    stack, waits, _ = await _stack()
    stack.ingest.request_started(stack.session, _request("req_pending"))
    with pytest.raises(PageHandError) as raised:
        await waits.wait(stack.session, "network_idle", 200)
    error = raised.value
    assert error.code is ErrorCode.WAIT_TIMEOUT
    assert error.details["condition"] == "network_idle"
    assert error.details["in_flight"] == 1
    assert error.details["network_seq"] == stack.session.network_seq


@pytest.mark.parametrize("quiet", [-1, True, "100"])
async def test_quiet_ms_must_be_a_non_negative_integer(quiet: object) -> None:
    stack, waits, _ = await _stack()
    with pytest.raises(PageHandError) as raised:
        await waits.wait(stack.session, "network_idle", 100, quiet_ms=quiet)  # type: ignore[arg-type]
    assert raised.value.code is ErrorCode.SCHEMA_INVALID


async def test_quiet_window_is_capped_by_the_timeout_bound() -> None:
    _, _, network = await _stack()
    assert network._quiet(10**9) == Bounds().max_timeout_ms  # noqa: SLF001


# --------------------------------------------------------------------------- edges
async def test_other_conditions_keep_using_the_page_and_map_timeouts() -> None:
    clock = FakeClock()
    page = FakePage(texts=set())
    sessions = SessionRegistry(FakeBrowserDriver(page), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    waits = WaitService(clock, FakeSleeper(clock), Bounds())
    with pytest.raises(PageHandError) as raised:
        await waits.wait(session, "text=Missing", 50)
    error = raised.value
    assert error.code is ErrorCode.WAIT_TIMEOUT
    assert error.details["condition"] == "text=Missing"
    assert error.details["network_seq"] == 0


async def test_network_idle_falls_back_to_the_page_without_a_recorder() -> None:
    clock = FakeClock()
    sessions = SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())
    session = await sessions.open(profile_id="default")
    waits = WaitService(clock, FakeSleeper(clock), Bounds())
    result = await waits.wait(session, "network_idle", 100)
    assert result["matched"] is True


async def _app() -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(FakePage()),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def test_page_wait_for_response_arguments_reach_the_recorder() -> None:
    app = await _app()
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        session = app.sessions.get(session_id)
        app.network_ingest.request_started(
            session,
            _request("req_dispatch", method="POST", url="https://app.test/api/cart"),
        )
        app.network_ingest.response_received(session, "req_dispatch", _response(200))

        result = await app.tools.dispatch(
            "page_wait_for",
            {
                "session_id": session_id,
                "condition": "response",
                "method": "POST",
                "url": "*/api/cart",
                "status": "2xx",
                "since_seq": 0,
                "timeout_ms": 500,
            },
        )
        assert result.ok is True
        assert result.data is not None
        assert result.data["request_id"] == "req_dispatch"
        assert result.data["status"] == 200
    finally:
        await app.close()
