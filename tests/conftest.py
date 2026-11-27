"""Shared fixtures for PageHand tests."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.model import Attributes, Element, ElementState, TextBlock
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper, SeqIdGenerator
from tests.fakes.extractor import FakeExtractor
from tests.support.seeded import shuffled_order


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """A27: a flaky-detector process runs its collection in a seeded random order.

    Only active when the detector set ``PAGEHAND_FLAKY_SEED``; an ordinary local/CI run
    keeps the deterministic file order. The order is reproducible for one seed, so a
    failure can be replayed with ``PAGEHAND_FLAKY_SEED=<seed>``.
    """
    raw = os.environ.get("PAGEHAND_FLAKY_SEED")
    if not raw:
        return
    shuffled_order(items, int(raw))


@pytest.fixture
def flaky_seed() -> int | None:
    """The detector's seed for this process, or ``None`` on an ordinary run."""
    raw = os.environ.get("PAGEHAND_FLAKY_SEED")
    return int(raw) if raw else None


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def sleeper(clock: FakeClock) -> FakeSleeper:
    return FakeSleeper(clock)


@pytest.fixture
def ids() -> SeqIdGenerator:
    return SeqIdGenerator()


@pytest.fixture
def page() -> FakePage:
    return FakePage(
        url="https://example.com/",
        title="Example",
        http_status=200,
        text_blocks=(
            TextBlock(id="tx_0000", kind="heading", tag="h1", text="Welcome", order=0),
            TextBlock(id="tx_0001", kind="paragraph", tag="p", text="Hello world", order=1),
        ),
        elements=(
            Element(
                id="el_test",
                ref=1,
                kind="link",
                role="link",
                tag="a",
                name="Next",
                text="Next",
                state=ElementState(),
                attributes=Attributes(href="/next"),
            ),
        ),
        selectors={".ready", "a.next"},
        texts={"Welcome"},
        urls={"/next"},
    )


@pytest.fixture
def driver(page: FakePage) -> FakeBrowserDriver:
    return FakeBrowserDriver(page)


@pytest.fixture
def extractor() -> FakeExtractor:
    return FakeExtractor()


@pytest.fixture
async def app(
    driver: FakeBrowserDriver,
    extractor: FakeExtractor,
    clock: FakeClock,
    sleeper: FakeSleeper,
) -> AsyncIterator[App]:
    app = await build_app(
        Config(real_io=False),
        driver=driver,
        extractor=extractor,
        clock=clock,
        sleeper=sleeper,
    )
    yield app
    await app.close()
