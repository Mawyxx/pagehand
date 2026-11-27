"""M3-FIX4 — deterministic teardown and opaque-origin checkpoint (P2)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from pagehand.adapters.playwright.driver import PlaywrightDriver
from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.readiness import WaitPolicy
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper, SeqIdGenerator
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.storage import FakeStorageOps


class _Closer:
    def __init__(self) -> None:
        self.closed = 0

    async def close(self) -> None:
        self.closed += 1


class _Stopper:
    def __init__(self) -> None:
        self.stopped = 0

    async def stop(self) -> None:
        self.stopped += 1


async def test_driver_close_closes_context_browser_and_playwright() -> None:
    driver = PlaywrightDriver(FakeClock(), SeqIdGenerator())
    context, browser, playwright = _Closer(), _Closer(), _Stopper()
    driver._context = context  # noqa: SLF001 - lifecycle under test
    driver._browser = browser  # noqa: SLF001
    driver._playwright = playwright  # noqa: SLF001
    await driver.close()
    assert (context.closed, browser.closed, playwright.stopped) == (1, 1, 1)
    assert driver._context is None and driver._browser is None  # noqa: SLF001
    assert driver._playwright is None  # noqa: SLF001
    await driver.close()  # idempotent: no second close attempt
    assert (context.closed, browser.closed, playwright.stopped) == (1, 1, 1)


async def test_driver_close_persistent_mode_has_no_browser() -> None:
    driver = PlaywrightDriver(FakeClock(), SeqIdGenerator())
    context, playwright = _Closer(), _Stopper()
    driver._context = context  # noqa: SLF001
    driver._playwright = playwright  # noqa: SLF001
    await driver.close()
    assert (context.closed, playwright.stopped) == (1, 1)


async def test_driver_close_still_attempts_every_handle_on_failure() -> None:
    class _Broken(_Closer):
        async def close(self) -> None:
            raise RuntimeError("context already gone")

    driver = PlaywrightDriver(FakeClock(), SeqIdGenerator())
    broken, browser, playwright = _Broken(), _Closer(), _Stopper()
    driver._context = broken  # noqa: SLF001
    driver._browser = browser  # noqa: SLF001
    driver._playwright = playwright  # noqa: SLF001
    with pytest.raises(PageHandError) as raised:
        await driver.close()
    assert raised.value.code is ErrorCode.INTERNAL_ERROR
    assert browser.closed == 1 and playwright.stopped == 1


class _SecurityPage(FakePage):
    """Real browsers throw SecurityError when a blank page touches storage."""

    async def evaluate(self, script: str) -> object:
        if "sessionStorage" in script or "indexedDB" in script or "caches" in script:
            self.evaluate_calls += 1
            raise PageHandError(ErrorCode.INTERNAL_ERROR, "SecurityError: opaque origin")
        return await super().evaluate(script)


async def _durable_app(tmp_path: Path, page: FakePage) -> App:
    clock = FakeClock()
    return await build_app(
        Config(
            real_io=False,
            durable_profiles=True,
            db_path=tmp_path / "pagehand.db",
            persistent_root=tmp_path / "profiles",
        ),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
    )


async def test_blank_origin_checkpoint_is_a_noop_and_close_does_not_raise(
    tmp_path: Path,
) -> None:
    page = _SecurityPage(url="about:blank")
    app = await _durable_app(tmp_path, page)
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "blank"})
    assert opened.ok is True, opened.error
    assert opened.data is not None
    await app.close()  # App.close checkpoints every live session
    assert page.evaluate_calls == 0


async def test_blank_origin_checkpoint_returns_an_empty_state(tmp_path: Path) -> None:
    page = _SecurityPage(url="about:blank")
    app = await _durable_app(tmp_path, page)
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "blank"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        checkpoint = await app.tools.dispatch(
            "page_session", {"action": "checkpoint", "session_id": session_id}
        )
        assert checkpoint.ok is True, checkpoint.error
        assert page.evaluate_calls == 0
    finally:
        await app.close()


def test_fake_reload_applies_pending_local_storage() -> None:
    page = FakePage(url="https://app.test/")
    page.pending_local = {"https://app.test": {"theme": "dark"}}
    asyncio.run(page.reload(WaitPolicy.auto()))
    assert page.local_storage["https://app.test"] == {"theme": "dark"}


def test_opaque_origin_helper() -> None:
    from pagehand.adapters.playwright.state import opaque_origin

    assert opaque_origin("about:blank") is True
    assert opaque_origin("data:text/html,<h1>x</h1>") is True
    assert opaque_origin("") is True
    assert opaque_origin("https://app.test/") is False
