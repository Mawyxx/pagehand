"""STABILITY S1–S8 regression tests on deterministic fakes."""

from __future__ import annotations

from pagehand.composition import build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode
from pagehand.domain.model import Attributes, Element, ElementState, TextBlock
from pagehand.ports.browser import PageHandle
from pagehand.ports.extractor import ExtractOptions, RawPage
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


class SpyExtractor(FakeExtractor):
    def __init__(self, page: FakePage) -> None:
        self.page = page
        self.ready_calls_at_extract = -1

    async def extract(self, page: PageHandle, options: ExtractOptions) -> RawPage:
        self.ready_calls_at_extract = self.page.evaluate_calls
        return await super().extract(page, options)


class RaisingPage(FakePage):
    async def evaluate(self, script: str) -> object:
        raise RuntimeError("Execution context was destroyed")


async def _app(page: FakePage, extractor=None, clock=None, sleeper=None):
    clock = clock or FakeClock()
    return await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=extractor or FakeExtractor(),
        clock=clock,
        sleeper=sleeper or FakeSleeper(clock),
    )


async def _open(app) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def test_s1_readiness_gate_before_extraction() -> None:
    page = FakePage(text_blocks=(TextBlock(id="tx_0", kind="heading", tag="h1", text="Hi"),))
    extractor = SpyExtractor(page)
    app = await _app(page, extractor)
    try:
        session_id = await _open(app)
        read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        assert read.ok is True
        assert extractor.ready_calls_at_extract >= 1
    finally:
        await app.close()


async def test_s2_response_carries_navigation_context() -> None:
    page = FakePage(text_blocks=(TextBlock(id="tx_0", kind="heading", tag="h1", text="Hi"),))
    app = await _app(page)
    try:
        session_id = await _open(app)
        read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        assert read.ok is True
        for key in (
            "url",
            "final_url",
            "http_status",
            "ready_state",
            "duration_ms",
            "trace_seq",
            "audit_seq",
        ):
            assert key in read.meta, key
    finally:
        await app.close()


async def test_s4_empty_page_is_typed() -> None:
    page = FakePage(body=True, text_blocks=())
    app = await _app(page)
    try:
        session_id = await _open(app)
        observed = await app.tools.dispatch(
            "page_read", {"mode": "observe", "session_id": session_id}
        )
        assert observed.ok is True
        assert observed.data is not None
        assert observed.data["page"]["text"]["empty"] is True
        text = await app.tools.dispatch("page_read", {"mode": "text", "session_id": session_id})
        assert text.ok is True
        assert text.data is not None
        assert text.data["empty"] is True
    finally:
        await app.close()


async def test_s5_element_ids_are_stable_across_reads() -> None:
    page = FakePage(
        elements=(
            Element(
                id="el_stable",
                ref=1,
                kind="button",
                role="button",
                tag="button",
                name="Go",
                text="Go",
                state=ElementState(),
                attributes=Attributes(),
            ),
        )
    )
    app = await _app(page)
    try:
        session_id = await _open(app)
        first = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        second = await app.tools.dispatch(
            "page_read", {"mode": "observe", "session_id": session_id}
        )
        assert first.data is not None and second.data is not None
        first_ids = [item["id"] for item in first.data["page"]["elements"]]
        second_ids = [item["id"] for item in second.data["page"]["elements"]]
        assert first_ids == second_ids == ["el_stable"]
    finally:
        await app.close()


async def test_s6_wait_timeout_is_named_and_retryable() -> None:
    page = FakePage(selectors={".present"})
    app = await _app(page)
    try:
        session_id = await _open(app)
        waited = await app.tools.dispatch(
            "page_wait_for", {"session_id": session_id, "condition": "selector=.missing"}
        )
        assert waited.ok is False
        assert waited.error is not None
        assert waited.error["code"] == ErrorCode.WAIT_TIMEOUT
        assert waited.error["retryable"] is True
    finally:
        await app.close()


async def test_s7_raw_context_error_is_mapped() -> None:
    page = RaisingPage()
    app = await _app(page)
    try:
        session_id = await _open(app)
        read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        assert read.ok is False
        assert read.error is not None
        assert read.error["code"] == ErrorCode.EXECUTION_CONTEXT_DESTROYED
        assert read.error["retryable"] is True
    finally:
        await app.close()


async def test_s8_wait_uses_injected_sleeper() -> None:
    clock = FakeClock()
    sleeper = FakeSleeper(clock)
    app = await _app(FakePage(), clock=clock, sleeper=sleeper)
    try:
        session_id = await _open(app)
        waited = await app.tools.dispatch(
            "page_wait_for", {"session_id": session_id, "condition": "ms=10"}
        )
        assert waited.ok is True
        assert sleeper.sleeps == [10]
    finally:
        await app.close()
