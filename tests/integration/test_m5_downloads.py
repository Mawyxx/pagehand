"""M5-D2 — one real Chromium download smoke (opt-in).

skipped_steps: real_browser_download — needs ``PAGEHAND_BROWSER_SMOKE=1`` and an
installed Chromium; the deterministic logic (early replay, overflow, monitor,
popup bound, teardown) is locked by ``tests/unit/test_m5_download_bridge.py``.
This test proves only the engine fact: a loopback ``Content-Disposition``
attachment becomes one download event, its exact suggested filename, its exact
byte count and the real staged path.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from pagehand.adapters.playwright.download_bridge import DownloadBridge
from pagehand.adapters.playwright.driver import PlaywrightDriver
from pagehand.adapters.system.clock import SystemClock
from pagehand.adapters.system.ids import SystemIdGenerator
from pagehand.domain.download_name import profile_key
from pagehand.domain.readiness import WaitPolicy
from pagehand.ports.browser import BrowserOptions
from pagehand.ports.downloads import DownloadFacts, DownloadScope, ObservedDecision
from tests.fixtures.server import DOWNLOAD_BODY, FixtureServer

pytestmark = pytest.mark.skipif(
    os.environ.get("PAGEHAND_BROWSER_SMOKE") != "1",
    reason="set PAGEHAND_BROWSER_SMOKE=1 to run the real download smoke test",
)


class _Sink:
    def __init__(self) -> None:
        self.observed: list[str] = []
        self.completed: list[tuple[str, DownloadFacts, object]] = []
        self.failed: list[tuple[str, str]] = []
        self.done = asyncio.Event()

    def on_observed(
        self, scope: DownloadScope, facts: DownloadFacts, transfer: object
    ) -> ObservedDecision:
        self.observed.append(str(getattr(transfer, "suggested_filename", "")))
        return ObservedDecision(download_id="dl_1", monitor=True)

    async def on_completed(
        self, scope: DownloadScope, download_id: str, facts: DownloadFacts, transfer: object
    ) -> None:
        self.completed.append((download_id, facts, transfer))
        self.done.set()

    async def on_failed(
        self, scope: DownloadScope, download_id: str, reason: str, transfer: object
    ) -> None:
        self.failed.append((download_id, reason))
        self.done.set()

    async def on_aborted(self, scope: DownloadScope, download_id: str, transfer: object) -> None:
        self.done.set()


async def test_a_content_disposition_attachment_becomes_one_completed_download() -> None:
    with FixtureServer() as server:
        driver = PlaywrightDriver(SystemClock(), SystemIdGenerator())
        page = await driver.open_page(BrowserOptions(headless=True, accept_downloads=True))
        sink = _Sink()
        scope = DownloadScope(
            session_id="s_1", profile_id="smoke", profile_key=profile_key("smoke")
        )
        bridge = DownloadBridge(sink, SystemClock(), scope)
        await page.bind_downloads(bridge)
        staged = b""
        try:
            await page.goto(f"{server.base_url}/download-page", WaitPolicy.auto())
            await page.click("a#dl")
            await asyncio.wait_for(sink.done.wait(), 15)
            if sink.completed:
                # The engine temp is removed when the page/context closes, so the
                # exact bytes are read while the session is still open.
                staged = Path(sink.completed[0][1].staging_path).read_bytes()
        finally:
            await page.close()
            await driver.close()

    assert sink.observed == ["report.zip"]
    assert sink.failed == []
    assert len(sink.completed) == 1
    download_id, facts, transfer = sink.completed[0]
    assert download_id == "dl_1"
    assert facts.bytes == len(DOWNLOAD_BODY)
    assert staged == DOWNLOAD_BODY
    assert getattr(transfer, "url", "").endswith("/download")
    assert getattr(transfer, "page_url", "").endswith("/download-page")
