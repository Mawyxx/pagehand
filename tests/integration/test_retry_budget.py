"""Retry budget and readiness scenarios."""

from __future__ import annotations

from pagehand.composition import build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import TextBlock
from pagehand.ports.browser import PageHandle
from pagehand.ports.extractor import ExtractOptions, RawPage
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


class AlwaysContextDestroyed(FakeExtractor):
    async def extract(self, page: PageHandle, options: ExtractOptions) -> RawPage:
        raise PageHandError(
            ErrorCode.EXECUTION_CONTEXT_DESTROYED, "Execution context was destroyed"
        )


class FlakyNavigationPage(FakePage):
    def __init__(self) -> None:
        super().__init__(
            text_blocks=(TextBlock(id="tx_0", kind="heading", tag="h1", text="Ready"),)
        )
        self.failures = 1

    async def evaluate(self, script: str) -> object:
        if self.failures > 0:
            self.failures -= 1
            raise PageHandError(ErrorCode.NAVIGATION_IN_PROGRESS, "navigating")
        return await super().evaluate(script)


async def test_read_retry_budget_exhausted() -> None:
    clock = FakeClock()
    sleeper = FakeSleeper(clock)
    app = await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(FakePage()),
        extractor=AlwaysContextDestroyed(),
        clock=clock,
        sleeper=sleeper,
    )
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        assert read.ok is False
        assert read.error is not None
        assert read.error["code"] == ErrorCode.RETRY_BUDGET_EXCEEDED
        assert sleeper.sleeps == [50, 100, 200]
    finally:
        await app.close()


async def test_navigation_in_progress_is_retried() -> None:
    clock = FakeClock()
    sleeper = FakeSleeper(clock)
    page = FlakyNavigationPage()
    app = await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=sleeper,
    )
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        assert read.ok is True
        assert page.failures == 0
        assert sleeper.sleeps == [50]
    finally:
        await app.close()


async def test_page_not_ready_is_named_after_retries() -> None:
    clock = FakeClock()
    sleeper = FakeSleeper(clock)
    page = FakePage(body=False)
    app = await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=sleeper,
    )
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        assert read.ok is False
        assert read.error is not None
        assert read.error["code"] == ErrorCode.PAGE_NOT_READY
        assert "retry_budget" in read.error["context"]
    finally:
        await app.close()
