"""M0 read retry: context-destroyed is retried for reads."""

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


class FlakyExtractor(FakeExtractor):
    def __init__(self) -> None:
        self.calls = 0

    async def extract(self, page: PageHandle, options: ExtractOptions) -> RawPage:
        self.calls += 1
        if self.calls == 1:
            raise PageHandError(
                ErrorCode.EXECUTION_CONTEXT_DESTROYED,
                "Execution context was destroyed",
            )
        return await super().extract(page, options)


async def test_read_retries_context_destroyed_once() -> None:
    clock = FakeClock()
    sleeper = FakeSleeper(clock)
    page = FakePage(text_blocks=(TextBlock(id="tx_0", kind="heading", tag="h1", text="Hi"),))
    extractor = FlakyExtractor()
    app = await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=extractor,
        clock=clock,
        sleeper=sleeper,
    )
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        assert read.ok is True
        assert extractor.calls == 2
        assert sleeper.sleeps == [50]
    finally:
        await app.close()
