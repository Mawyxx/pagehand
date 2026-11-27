"""T-030 — text pagination: non-overlapping chunks with stable cursor."""

from __future__ import annotations

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.model import TextBlock
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


async def _app() -> App:
    clock = FakeClock()
    page = FakePage(
        text_blocks=(
            TextBlock(id="tx_0", kind="heading", tag="h1", text="Title"),
            TextBlock(id="tx_1", kind="paragraph", tag="p", text="First paragraph"),
            TextBlock(id="tx_2", kind="paragraph", tag="p", text="Second paragraph"),
        )
    )
    return await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def test_text_pagination_is_non_overlapping() -> None:
    app = await _app()
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        chunks: list[str] = []
        cursor = None
        for _ in range(10):
            payload = {"mode": "text", "session_id": session_id, "max_chars": 8}
            if cursor:
                payload["cursor"] = cursor
            result = await app.tools.dispatch("page_read", payload)
            assert result.ok is True
            assert result.data is not None
            chunks.append(str(result.data["text"]))
            cursor = result.data["cursor"]
            if not cursor:
                break
        combined = "".join(chunks)
        assert combined == "Title\nFirst paragraph\nSecond paragraph"
    finally:
        await app.close()
