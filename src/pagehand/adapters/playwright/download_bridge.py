"""Playwright download bridge — the one engine edge for browser downloads.

Why a bridge: Playwright hands the application a live ``Download`` object whose
body is not on disk yet. The application owns the lifecycle and the policy
(ADR 0072); this adapter only maps one engine object to the ``DownloadTransfer``
port (``download_transfer``), asks the sink once at observe time
(``on_observed``) and forwards exactly one terminal fact (complete / failed /
abort). Nothing here renames a file, writes the jail, chooses a directory or
decides policy: the name sanitizer and the store live in domain/adapters
(K1/A06/A35).

``PlaywrightPage`` buffers events that arrive before the session binds its
bridge (a persistent profile auto-downloads on open) and replays them here in
arrival order, so this bridge sees every event exactly once. A popup download is
observed through the same sink, bounded to ``POPUP_MAX`` live popup pages
(ARCH §4.3): capture completeness, not multi-tab support.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pagehand.adapters.playwright.download_transfer import (
    PlaywrightDownload,
    failure_reason,
)
from pagehand.ports.clock import Clock
from pagehand.ports.downloads import (
    DownloadFacts,
    DownloadScope,
    DownloadSink,
    ObservedDecision,
)

POPUP_MAX = 8
# At observe time nothing is measured yet; only ``on_completed`` carries the
# measured bytes and staging path (ARCH §4.4). A sink must never treat this as
# the completion fact.
_OBSERVE_FACTS = DownloadFacts(bytes=0, staging_path="")


class DownloadBridge:
    """One page's download listener bound to one session-scoped sink."""

    def __init__(self, sink: DownloadSink, clock: Clock, session_scope: DownloadScope) -> None:
        self._sink = sink
        self._clock = clock
        self._scope = session_scope
        self._page: Any = None
        self._popups: list[Any] = []
        self._handlers: list[tuple[Any, str, Callable[..., None]]] = []
        self._open: dict[str, PlaywrightDownload] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._cancels: set[asyncio.Task[None]] = set()
        self._closed = False
        self.failures = 0
        self.popup_overflow = 0
        self.late_callbacks = 0

    # -- lifecycle ---------------------------------------------------------

    async def attach(self, page: Any) -> None:
        """Install the popup listener once.

        The page's own ``download`` event is owned by ``PageDownloadsMixin`` (it
        must buffer before the bridge exists) and reaches us through ``feed``; a
        popup exists only after binding, so its listener is installed here.
        """
        if self._page is not None or self._closed:
            return
        self._page = page
        self._listen(page, "popup", self._add_popup)

    async def unbind(self) -> None:
        """Stop callbacks, cancel monitors and abort every unfinished transfer."""
        if self._closed:
            return
        self._closed = True
        self._detach()
        monitors = list(self._tasks)
        for task in monitors:
            task.cancel()
        pending = [*monitors, *self._cancels]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        for download_id in sorted(self._open, key=lambda item: self._open[item].at_ms):
            transfer = self._open.pop(download_id)
            try:
                await self._sink.on_aborted(self._scope, download_id, transfer)
            except Exception:  # a release callback never fails the close (A10)
                self.failures += 1
        self._open.clear()

    async def close(self) -> None:
        """Terminal teardown; idempotent and safe after ``unbind``."""
        await self.unbind()
        self._tasks.clear()
        self._cancels.clear()
        self._popups.clear()
        self._page = None

    # -- engine callbacks --------------------------------------------------

    def feed(self, download: Any, page_url: str, at_ms: int) -> None:
        """One engine event: observe synchronously, then monitor in a task."""
        if self._closed:
            self.late_callbacks += 1
            return
        transfer = PlaywrightDownload(download, page_url=page_url, at_ms=at_ms)
        decision = self._observe(transfer)
        if decision is None or not decision.monitor:
            self._cancel(transfer)
            return
        self._open[decision.download_id] = transfer
        self._start(decision.download_id, transfer)

    def _accept(self, download: Any, page: Any) -> None:
        self.feed(download, str(getattr(page, "url", "") or ""), self._clock.now_ms())

    def _add_popup(self, popup: Any) -> None:
        if self._closed:
            self.late_callbacks += 1
            return
        if len(self._popups) >= POPUP_MAX:
            self.popup_overflow += 1
            return
        self._popups.append(popup)

        def on_download(download: Any) -> None:
            self._accept(download, popup)

        def on_close() -> None:
            self._forget_popup(popup)

        self._listen(popup, "download", on_download)
        self._listen(popup, "close", on_close)

    def _forget_popup(self, popup: Any) -> None:
        if popup in self._popups:
            self._popups.remove(popup)
        self._handlers = [item for item in self._handlers if item[0] is not popup]

    def _listen(self, page: Any, event: str, handler: Callable[..., None]) -> None:
        install = getattr(page, "on", None)
        if not callable(install):
            return
        try:
            install(event, handler)
        except Exception:  # a page that cannot listen is counted, not fatal
            self.failures += 1
            return
        self._handlers.append((page, event, handler))

    def _detach(self) -> None:
        handlers, self._handlers = self._handlers, []
        for page, event, handler in reversed(handlers):
            remove = getattr(page, "remove_listener", None)
            if not callable(remove):
                continue
            try:
                remove(event, handler)
            except Exception:  # the page may already be gone; close follows
                self.failures += 1

    # -- observe / monitor -------------------------------------------------

    def _observe(self, transfer: PlaywrightDownload) -> ObservedDecision | None:
        try:
            return self._sink.on_observed(self._scope, _OBSERVE_FACTS, transfer)
        except Exception:  # allocation only; a failure cancels, never raises
            self.failures += 1
            return None

    def _start(self, download_id: str, transfer: PlaywrightDownload) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.failures += 1
            self._open.pop(download_id, None)
            self._cancel(transfer)
            return
        task = loop.create_task(self._monitor(download_id, transfer))
        self._tasks.add(task)
        task.add_done_callback(self._monitor_done)

    async def _monitor(self, download_id: str, transfer: PlaywrightDownload) -> None:
        try:
            path = await transfer.path()
        except Exception:
            await self._fail(download_id, transfer, "engine_error")
            return
        if path is None:
            await self._fail(download_id, transfer, await self._reason(transfer))
            return
        try:
            size = Path(path).stat().st_size
        except OSError:
            await self._fail(download_id, transfer, "no_path")
            return
        await self._complete(download_id, transfer, DownloadFacts(bytes=size, staging_path=path))

    async def _reason(self, transfer: PlaywrightDownload) -> str:
        try:
            return failure_reason(await transfer.failure())
        except Exception:
            self.failures += 1
            return "engine_error"

    async def _complete(
        self, download_id: str, transfer: PlaywrightDownload, facts: DownloadFacts
    ) -> None:
        if not self._claim(download_id):
            self.late_callbacks += 1
            return
        try:
            await self._sink.on_completed(self._scope, download_id, facts, transfer)
        except Exception:  # the sink owns its failure; the bridge only counts
            self.failures += 1

    async def _fail(self, download_id: str, transfer: PlaywrightDownload, reason: str) -> None:
        if not self._claim(download_id):
            self.late_callbacks += 1
            return
        try:
            await self._sink.on_failed(self._scope, download_id, reason, transfer)
        except Exception:
            self.failures += 1

    def _claim(self, download_id: str) -> bool:
        """Exactly one terminal callback per download id."""
        if download_id not in self._open:
            return False
        del self._open[download_id]
        return True

    def _cancel(self, transfer: PlaywrightDownload) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.failures += 1
            return
        task = loop.create_task(transfer.cancel())
        self._cancels.add(task)
        task.add_done_callback(self._cancel_done)

    def _monitor_done(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        self._task_failed(task)

    def _cancel_done(self, task: asyncio.Task[None]) -> None:
        self._cancels.discard(task)
        self._task_failed(task)

    def _task_failed(self, task: asyncio.Task[None]) -> None:
        if not task.cancelled() and task.exception() is not None:
            self.failures += 1

    @property
    def pending(self) -> int:
        """Monitor tasks still running (strongly referenced)."""
        return len(self._tasks)

    @property
    def unfinished(self) -> int:
        """Downloads observed but not yet terminal."""
        return len(self._open)


__all__ = ["DownloadBridge", "POPUP_MAX", "PlaywrightDownload", "failure_reason"]
