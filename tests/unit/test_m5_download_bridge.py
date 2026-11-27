"""M5-D2 — Playwright download bridge and the bounded early buffer.

Covers the adapter edge only: one observe call per engine event, exactly one
terminal callback, an ordered replay of events that arrived before binding,
overflow cancel, popup capture, clean teardown and the guard that this layer
applies no file-name policy. No real browser and no application service; the
sink is a recording double.
"""

from __future__ import annotations

import asyncio
import inspect
from pathlib import Path
from typing import Any

from pagehand.adapters.playwright import download_bridge as bridge_module
from pagehand.adapters.playwright.download_bridge import (
    POPUP_MAX,
    DownloadBridge,
    PlaywrightDownload,
    failure_reason,
)
from pagehand.adapters.playwright.page_downloads import EARLY_MAX
from pagehand.adapters.playwright.page_handle import PlaywrightPage
from pagehand.ports.downloads import DownloadFacts, DownloadScope, ObservedDecision
from tests.fakes.clock import FakeClock, SeqIdGenerator

SCOPE = DownloadScope(session_id="s_1", profile_id="p_1", profile_key="k" * 32)


class FakeDownload:
    """Playwright ``Download`` double: the engine facts are attributes."""

    def __init__(
        self,
        name: str = "report.zip",
        url: str = "https://app.test/file",
        *,
        path: str | None = None,
        failure: str | None = None,
        block: bool = False,
    ) -> None:
        self.suggested_filename = name
        self.url = url
        self._path = path
        self._failure = failure
        self._block = block
        self.saves: list[str] = []
        self.deleted = 0
        self.canceled = 0

    async def path(self) -> str | None:
        if self._block:
            await asyncio.Event().wait()
        return self._path

    async def failure(self) -> str | None:
        return self._failure

    async def save_as(self, path: str) -> None:
        self.saves.append(path)

    async def delete(self) -> None:
        self.deleted += 1

    async def cancel(self) -> None:
        self.canceled += 1


class FakeSink:
    def __init__(self, *, monitor: bool = True) -> None:
        self.monitor = monitor
        self.observed: list[tuple[str, str, DownloadScope]] = []
        self.completed: list[tuple[str, DownloadFacts, PlaywrightDownload]] = []
        self.failed: list[tuple[str, str]] = []
        self.aborted: list[str] = []
        self.done = asyncio.Event()
        self._seq = 0

    def on_observed(
        self, scope: DownloadScope, facts: DownloadFacts, transfer: Any
    ) -> ObservedDecision:
        self._seq += 1
        download_id = f"dl_{self._seq}"
        self.observed.append((download_id, transfer.suggested_filename, scope))
        return ObservedDecision(download_id=download_id, monitor=self.monitor)

    async def on_completed(
        self, scope: DownloadScope, download_id: str, facts: DownloadFacts, transfer: Any
    ) -> None:
        self.completed.append((download_id, facts, transfer))
        self.done.set()

    async def on_failed(
        self, scope: DownloadScope, download_id: str, reason: str, transfer: Any
    ) -> None:
        self.failed.append((download_id, reason))
        self.done.set()

    async def on_aborted(self, scope: DownloadScope, download_id: str, transfer: Any) -> None:
        self.aborted.append(download_id)
        self.done.set()


class FakePage:
    """Emitter double for the Playwright page the handle wraps."""

    def __init__(self, url: str = "https://app.test/start") -> None:
        self.url = url
        self.listeners: dict[str, list[Any]] = {}
        self.closed = False

    def on(self, event: str, handler: Any) -> None:
        self.listeners.setdefault(event, []).append(handler)

    def remove_listener(self, event: str, handler: Any) -> None:
        if handler in self.listeners.get(event, []):
            self.listeners[event].remove(handler)

    def emit(self, event: str, *args: object) -> None:
        for handler in list(self.listeners.get(event, [])):
            handler(*args)

    def count(self, event: str) -> int:
        return len(self.listeners.get(event, []))

    async def close(self) -> None:
        self.closed = True


def _handle(url: str = "https://app.test/start") -> PlaywrightPage:
    return PlaywrightPage(FakePage(url), FakeClock(), SeqIdGenerator())


def _bridge(sink: FakeSink, *, now_ms: int = 1_000) -> DownloadBridge:
    clock = FakeClock(now_ms)
    return DownloadBridge(sink, clock, SCOPE)


async def _wait(sink: FakeSink) -> None:
    await asyncio.wait_for(sink.done.wait(), 2)


async def test_bridge_replays_early_downloads_in_arrival_order() -> None:
    page = _handle()
    page._page.emit("download", FakeDownload("first.txt"))
    page._page.emit("download", FakeDownload("second.txt"))
    assert page._early_dropped == 0
    sink = FakeSink(monitor=False)
    await page.bind_downloads(_bridge(sink))

    assert [name for _, name, _ in sink.observed] == ["first.txt", "second.txt"]
    await page.close_downloads()


async def test_early_buffer_overflow_cancels_the_oldest_and_counts() -> None:
    page = _handle()
    downloads = [FakeDownload(f"f{index}.bin") for index in range(EARLY_MAX + 1)]
    for download in downloads:
        page._page.emit("download", download)

    assert page._early_dropped == 1
    sink = FakeSink(monitor=False)
    await page.bind_downloads(_bridge(sink))
    await page.close_downloads()

    assert downloads[0].canceled == 1
    assert [name for _, name, _ in sink.observed] == [
        item.suggested_filename for item in downloads[1:]
    ]


async def test_missing_path_is_a_bounded_failure() -> None:
    page = _handle()
    sink = FakeSink()
    await page.bind_downloads(_bridge(sink))
    page._page.emit("download", FakeDownload("broken.bin", failure="net::ERR_FAILED"))

    await _wait(sink)
    assert sink.failed == [("dl_1", "network_error")]
    assert sink.completed == []
    await page.close_downloads()


async def test_completion_reports_exact_bytes_and_staging_path(tmp_path: Path) -> None:
    staged = tmp_path / "staged.part"
    staged.write_bytes(b"abc")
    page = _handle()
    sink = FakeSink()
    await page.bind_downloads(_bridge(sink))
    page._page.emit("download", FakeDownload("report.zip", path=str(staged)))

    await _wait(sink)
    download_id, facts, transfer = sink.completed[0]
    assert download_id == "dl_1"
    assert facts == DownloadFacts(bytes=3, staging_path=str(staged))
    assert transfer.suggested_filename == "report.zip"
    assert transfer.page_url == "https://app.test/start"
    assert transfer.at_ms == 1_000
    await page.close_downloads()


async def test_monitor_false_cancels_without_a_task_or_record() -> None:
    page = _handle()
    sink = FakeSink(monitor=False)
    bridge = _bridge(sink)
    await page.bind_downloads(bridge)
    download = FakeDownload("blocked.bin")
    page._page.emit("download", download)

    assert bridge.pending == 0
    assert bridge.unfinished == 0
    await page.close_downloads()
    assert download.canceled == 1
    assert sink.completed == [] and sink.failed == []


async def test_unbind_cancels_monitors_and_aborts_unfinished() -> None:
    page = _handle()
    sink = FakeSink()
    bridge = _bridge(sink)
    await page.bind_downloads(bridge)
    page._page.emit("download", FakeDownload("slow.bin", block=True))
    assert bridge.pending == 1

    await bridge.unbind()
    assert bridge.pending == 0
    assert bridge.unfinished == 0
    assert sink.aborted == ["dl_1"]
    await bridge.close()
    await page.close_downloads()


async def test_late_callback_after_close_is_dropped_and_counted() -> None:
    sink = FakeSink()
    bridge = _bridge(sink)
    await bridge.close()
    bridge.feed(FakeDownload(), "https://app.test/start", 1)

    assert bridge.late_callbacks == 1
    assert sink.observed == []


async def test_popup_downloads_share_the_sink_and_are_bounded() -> None:
    page = _handle()
    sink = FakeSink()
    bridge = _bridge(sink)
    await page.bind_downloads(bridge)
    popups = [FakePage(f"https://app.test/popup/{index}") for index in range(POPUP_MAX + 1)]
    for popup in popups:
        page._page.emit("popup", popup)

    assert bridge.popup_overflow == 1
    popups[-1].emit("download", FakeDownload("ignored.bin"))
    assert sink.observed == []
    popups[0].emit("download", FakeDownload("popup.bin", path=None, failure="canceled"))
    await _wait(sink)
    assert sink.failed == [("dl_1", "canceled")]

    popups[0].emit("close")
    page._page.emit("popup", FakePage("https://app.test/popup/again"))
    assert bridge.popup_overflow == 1
    await page.close_downloads()


async def test_transfer_delegates_save_and_delete() -> None:
    download = FakeDownload()
    transfer = PlaywrightDownload(download, page_url="https://app.test/p", at_ms=7)
    await transfer.save_as("C:/jail/temp.part")
    await transfer.delete()

    assert download.saves == ["C:/jail/temp.part"]
    assert download.deleted == 1


async def test_bridge_applies_no_name_policy() -> None:
    page = _handle()
    sink = FakeSink(monitor=False)
    await page.bind_downloads(_bridge(sink))
    hostile = "../../CON:/evil.exe"
    page._page.emit("download", FakeDownload(hostile))

    assert sink.observed[0][1] == hostile
    source = inspect.getsource(bridge_module)
    assert "download_name" not in source
    assert "FsDownloadStore" not in source
    assert "prepare_staging" not in source
    await page.close_downloads()


def test_failure_reason_is_a_bounded_vocabulary() -> None:
    assert failure_reason(None) == "no_path"
    assert failure_reason("") == "no_path"
    assert failure_reason("net::ERR_ABORTED") == "canceled"
    assert failure_reason("download canceled") == "canceled"
    assert failure_reason("net::ERR_CONNECTION_RESET") == "network_error"
    assert failure_reason("Timeout 30000ms exceeded") == "network_error"
    assert failure_reason("something odd") == "engine_error"


async def test_page_close_tears_the_download_edge_down_before_the_page() -> None:
    page = _handle()
    sink = FakeSink()
    bridge = _bridge(sink)
    await page.bind_downloads(bridge)
    await page.close()

    assert page._downloads_closed is True
    assert page._download_bridge is None
    assert page._page.closed is True
    bridge.feed(FakeDownload(), "https://app.test/start", 1)
    assert bridge.late_callbacks == 1
