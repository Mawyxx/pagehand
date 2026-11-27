"""M0 perf smoke: bounded snapshot of a 10k-element page stays within budget."""

from __future__ import annotations

import time

from pagehand.composition import build_app
from pagehand.config import Config
from pagehand.domain.bounds import Bounds
from pagehand.domain.model import Attributes, Element, ElementState, TextBlock
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


def _elements(count: int) -> tuple[Element, ...]:
    return tuple(
        Element(
            id=f"el_{index:012d}",
            ref=index,
            kind="button",
            role="button",
            tag="button",
            name=f"Button {index}",
            text=f"Button {index}",
            state=ElementState(),
            attributes=Attributes(),
        )
        for index in range(count)
    )


def _blocks(count: int) -> tuple[TextBlock, ...]:
    return tuple(
        TextBlock(id=f"tx_{index:04d}", kind="paragraph", tag="p", text=f"Text {index}")
        for index in range(count)
    )


async def test_snapshot_10k_elements_within_budget() -> None:
    clock = FakeClock()
    page = FakePage(elements=_elements(10_000), text_blocks=_blocks(1_000))
    app = await build_app(
        Config(
            real_io=False,
            bounds=Bounds(max_elements=20_000, max_text_chars=500_000),
        ),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        started = time.perf_counter()
        read = await app.tools.dispatch(
            "page_read",
            {
                "mode": "observe",
                "session_id": session_id,
                "max_elements": 10_000,
                "max_chars": 100_000,
            },
        )
        elapsed = time.perf_counter() - started
        assert read.ok is True
        assert elapsed < 2.0, f"snapshot took {elapsed:.3f}s"
    finally:
        await app.close()
