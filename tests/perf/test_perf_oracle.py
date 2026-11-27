"""Structural perf oracle — P-204 is deferred, not fake-measured (ADR 0037).

Why: a fake page cannot prove browser latency. This test keeps the part a fake
page *can* prove — 100 actions in one batch cause exactly one extraction — and
claims no wall-clock threshold. `design/PERF-LOCK-M2.md` marks every P-id as
`N/A(deferred-perf, ADR 0037, sunset M8)`; `perf-budget-gate` fails a measured
claim that has no mapped test.
"""

from __future__ import annotations

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.model import Attributes, Element, ElementState
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor

P204_ACTIONS = 100


def _element(index: int) -> Element:
    return Element(
        id=f"el_{index}",
        ref=index + 1,
        kind="button",
        role="button",
        tag="button",
        name=f"Button {index}",
        text=f"Button {index}",
        state=ElementState(),
        attributes=Attributes(),
        selector=f"#el_{index}",
    )


class _CountingExtractor(FakeExtractor):
    def __init__(self) -> None:
        self.calls = 0

    async def extract(self, page: object, options: object) -> object:
        self.calls += 1
        return await super().extract(page, options)  # type: ignore[arg-type]


async def _app(page: FakePage) -> tuple[App, _CountingExtractor]:
    clock = FakeClock()
    extractor = _CountingExtractor()
    app = await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=extractor,
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    return app, extractor


async def test_p204_batch_act_one_extract_100_actions() -> None:
    """P-204 structural oracle: one extraction per action batch (no timing claim)."""
    page = FakePage(url="https://example.com/", elements=tuple(_element(i) for i in range(3)))
    app, extractor = await _app(page)
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        assert read.ok is True, read.error
        before = extractor.calls
        batch = [
            {"type": "click", "element_id": f"el_{index % 3}"} for index in range(P204_ACTIONS)
        ]
        acted = await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": batch, "observe": "compact"},
        )
        assert acted.ok is True, acted.error
        assert acted.data is not None
        assert len(acted.data["results"]) == P204_ACTIONS
        assert extractor.calls - before == 1, "one extraction per action batch"
    finally:
        await app.close()
