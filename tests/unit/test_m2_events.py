"""T-204/T-205/T-206/T-500 — event ring, coalescing and push/pull truth."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from pagehand.application.events import EventService
from pagehand.application.session import Session
from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.events import (
    MAX_CAPACITY,
    EventCursor,
    EventKind,
    EventRing,
    PageEvent,
)
from pagehand.domain.model import ConsoleSummary, Navigation, PageError
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


@dataclass
class Collector:
    events: list[PageEvent]

    def push(self, event: PageEvent) -> None:
        self.events.append(event)


class SpyExtractor(FakeExtractor):
    def __init__(self) -> None:
        self.calls = 0

    async def extract(self, page, options):  # type: ignore[no-untyped-def]
        self.calls += 1
        return await FakeExtractor.extract(self, page, options)


def _session(page: FakePage | None = None) -> Session:
    return Session(
        session_id="s_1",
        profile_id="p",
        owner_id="agent",
        page=page or FakePage(),
        tab_id="t_1",
        created_ms=0,
        last_seen_ms=0,
    )


def test_sequence_is_assigned_once_and_never_rewritten() -> None:
    ring = EventRing(capacity=10)
    first = ring.append(EventKind.NAVIGATION, {"navigation_id": "nav_1"}, 100)
    second = ring.append(EventKind.ACTION, {"type": "click"}, 110)
    assert first is not None and second is not None
    assert (first.seq, second.seq) == (1, 2)
    extracted = ring.pull(None, 10, 120)
    assert [(event.seq, event.kind) for event in extracted] == [
        (1, EventKind.NAVIGATION),
        (2, EventKind.ACTION),
    ]
    assert extracted[0].payload == {"navigation_id": "nav_1"}


def test_dom_mutations_coalesce_to_at_most_two_per_window() -> None:
    """T-205: 50 rapid mutations collapse; a pull flushes one truthful event."""
    ring = EventRing(capacity=100, settle_ms=400)
    for index in range(50):
        assert ring.append(EventKind.DOM_MUTATION, {"revision": f"r{index}"}, 100 + index) is None
    first_pull = ring.pull(None, 100, 160)
    assert [event.kind for event in first_pull] == [EventKind.DOM_MUTATION]
    assert first_pull[0].payload["count"] == 50
    assert first_pull[0].payload["revision"] == "r49"

    ring.append(EventKind.DOM_MUTATION, {"revision": "r50"}, 170)
    second_pull = ring.pull(first_pull[0].seq, 100, 180)
    dom_events = [
        event for event in (*first_pull, *second_pull) if event.kind is EventKind.DOM_MUTATION
    ]
    assert len(dom_events) == 2, "at most two dom_mutation events per settle window"


def test_non_mutation_flushes_pending_dom_in_order() -> None:
    ring = EventRing(capacity=10)
    ring.append(EventKind.DOM_MUTATION, {"revision": "r1"}, 100)
    action = ring.append(EventKind.ACTION, {"type": "click"}, 105)
    assert action is not None
    pulled = ring.pull(None, 10, 110)
    assert [event.kind for event in pulled] == [EventKind.DOM_MUTATION, EventKind.ACTION]
    assert [event.seq for event in pulled] == [1, 2]


def test_evicted_cursor_is_cursor_invalid_with_oldest_seq() -> None:
    """T-500: a lost gap is named; it is never a silent empty pull."""
    ring = EventRing(capacity=3)
    for index in range(5):
        ring.append(EventKind.ACTION, {"index": index}, 100 + index)
    assert ring.oldest_seq == 3
    assert [event.seq for event in ring.pull(0, 10, 200)] == [3, 4, 5]
    with pytest.raises(PageHandError) as caught:
        ring.pull(1, 10, 200)
    assert caught.value.code is ErrorCode.CURSOR_INVALID
    assert caught.value.details["oldest_seq"] == 3
    future = EventCursor(99).encode()
    assert EventCursor.decode(future).seq == 99


def test_ring_capacity_is_bounded_and_validated() -> None:
    ring = EventRing(capacity=1)
    ring.append(EventKind.ACTION, {"index": 0}, 1)
    ring.append(EventKind.ACTION, {"index": 1}, 2)
    assert len(ring) == 1 and ring.oldest_seq == 2
    with pytest.raises(ValueError):
        EventRing(capacity=0)
    with pytest.raises(ValueError):
        EventRing(capacity=MAX_CAPACITY + 1)


def test_push_and_pull_return_the_same_seq_and_kind_set() -> None:
    """T-206: notification delivery and pull read one ring truth."""
    clock = FakeClock()
    service = EventService(clock)
    session = _session()
    collector = Collector(events=[])
    service.subscribe(session, collector)
    service.record_navigation(
        session,
        Navigation(navigation_id="nav_1", from_url="/a", to_url="/b", status=200),
    )
    service.record_console(session, errors=1, warnings=0, delta=1)
    service.record_dom(session, revision="rev_1", added=1, removed=0, changed=2)
    service.record_action(session, index=0, action_type="fill", status="ok")
    pulled = service.pull(session.session_id, None, 200)
    pushed = [(event.seq, event.kind) for event in collector.events]
    assert pushed == [(event.seq, event.kind) for event in pulled]
    assert len(pushed) == 4


def test_pull_limit_is_bounded_and_cursor_is_opaque() -> None:
    service = EventService(FakeClock())
    session = _session()
    for index in range(3):
        service.record_action(session, index=index, action_type="press", status="ok")
    with pytest.raises(PageHandError) as low:
        service.pull(session.session_id, None, 0)
    assert low.value.code is ErrorCode.LIMIT_EXCEEDED
    with pytest.raises(PageHandError) as high:
        service.pull(session.session_id, None, 201)
    assert high.value.code is ErrorCode.LIMIT_EXCEEDED
    page = service.poll(session, None, 2)
    assert len(page["events"]) == 2
    assert isinstance(page["next_cursor"], str)
    tail = service.poll(session, str(page["next_cursor"]), 2)
    assert len(tail["events"]) == 1


def test_components_mark_request_and_response_unavailable() -> None:
    components = EventService(FakeClock()).components()
    assert components["request"].startswith("unavailable")
    assert components["response"].startswith("unavailable")
    for kind in ("navigation", "dom_mutation", "console", "page_error", "action"):
        assert components[kind] == "available"


async def _app(page: FakePage, extractor: SpyExtractor) -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=extractor,
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def test_navigation_console_and_page_error_events_are_observed() -> None:
    """T-204: navigation, console and error deltas arrive in causal order."""
    page = FakePage(url="https://example.com/start")
    app = await _app(page, SpyExtractor())
    try:
        session_id = await _open(app)
        navigated = await app.tools.dispatch(
            "page_nav",
            {"action": "goto", "session_id": session_id, "url": "https://example.com/next"},
        )
        assert navigated.ok is True
        page.console = ConsoleSummary(errors=2, warnings=1)
        page.page_errors = (PageError(message="boom", url=page.url),)
        acted = await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "press", "key": "Tab"}]},
        )
        assert acted.ok is True
        pulled = await app.tools.dispatch("page_read", {"mode": "events", "session_id": session_id})
        assert pulled.ok is True and pulled.data is not None
        kinds = [event["kind"] for event in pulled.data["events"]]
        assert "navigation" in kinds and "console" in kinds and "page_error" in kinds
        assert kinds.index("navigation") < kinds.index("console")
        assert "request" not in kinds and "response" not in kinds
        # M4 wires the real ingest owner, so the component is available even
        # when this particular page produced no network callback.
        assert pulled.data["components"]["request"] == "available"
        assert pulled.data["components"]["response"] == "available"
        assert pulled.data["oldest_seq"] >= 1
    finally:
        await app.close()


async def test_event_payloads_are_metadata_only_and_redacted() -> None:
    page = FakePage(url="https://example.com/start")
    app = await _app(page, SpyExtractor())
    try:
        session_id = await _open(app)
        await app.tools.dispatch(
            "page_nav",
            {
                "action": "goto",
                "session_id": session_id,
                "url": "https://example.com/next?token=secret-value",
            },
        )
        pulled = await app.tools.dispatch("page_read", {"mode": "events", "session_id": session_id})
        assert pulled.data is not None
        for event in pulled.data["events"]:
            payload = event["payload"]
            for forbidden in ("value", "values", "token", "cookie", "body", "password"):
                assert forbidden not in payload
        assert "secret-value" not in str(pulled.data)
    finally:
        await app.close()
