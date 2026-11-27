"""Early download buffering for ``PlaywrightPage`` (composition-only).

Why a mixin: the page handle is at the A11 size limit and the download listener
is a separate concern from DOM/action methods. Playwright installs the listener
unconditionally in ``__init__`` because a persistent profile can auto-download
before the session has bound its sink; the buffer is bounded and replayed in
arrival order, so the first download is not lost (ADR 0072 / ARCH §4.2).

Overflow cancels the oldest unobserved engine object and counts ``early_dropped``
(an honest diagnostic, never a fabricated record). No name sanitizer, no jail and
no policy live here; the mixin only moves live ``Download`` objects.
"""

from __future__ import annotations

import inspect
from collections import deque
from typing import Any

from pagehand.adapters.playwright.recorder_tasks import TaskScope
from pagehand.ports.clock import Clock

EARLY_MAX = 16


class PageDownloadsMixin:
    _page: Any
    _clock: Clock
    _closed: bool
    _download_early: deque[tuple[Any, str, int]]
    _download_bridge: Any
    _download_tasks: TaskScope
    _early_dropped: int
    _download_cancel_failures: int
    _downloads_closed: bool

    def _install_downloads(self) -> None:
        """Create the buffer and register the one download listener."""
        self._download_early = deque()
        self._download_bridge = None
        self._download_tasks = TaskScope()
        self._early_dropped = 0
        self._download_cancel_failures = 0
        self._downloads_closed = False
        install = getattr(self._page, "on", None)
        if callable(install):
            install("download", self._on_download)

    def _on_download(self, download: Any) -> None:
        if self._closed or self._downloads_closed:
            return
        page_url = str(getattr(self._page, "url", "") or "")
        at_ms = self._clock.now_ms()
        bridge = self._download_bridge
        if bridge is not None:
            bridge.feed(download, page_url, at_ms)
            return
        if len(self._download_early) >= EARLY_MAX:
            oldest, _, _ = self._download_early.popleft()
            self._early_dropped += 1
            self._cancel_download(oldest)
        self._download_early.append((download, page_url, at_ms))

    def _cancel_download(self, download: Any) -> None:
        """Bound the buffer: the oldest unobserved engine object is aborted."""
        cancel = getattr(download, "cancel", None)
        if not callable(cancel):
            self._download_cancel_failures += 1
            return
        try:
            pending = cancel()
        except Exception:  # the engine may already own a resolved object
            self._download_cancel_failures += 1
            return
        if inspect.isawaitable(pending):
            self._download_tasks.spawn(pending)

    async def bind_downloads(self, bridge: Any) -> None:
        """Attach the session bridge and replay the buffer in arrival order."""
        if self._closed or self._download_bridge is not None or self._downloads_closed:
            return
        self._download_bridge = bridge
        attach = getattr(bridge, "attach", None)
        if callable(attach):
            await attach(self._page)
        while self._download_early:
            download, page_url, at_ms = self._download_early.popleft()
            bridge.feed(download, page_url, at_ms)

    async def unbind_downloads(self) -> None:
        """Stop forwarding events now; the page may still be open for a moment."""
        bridge, self._download_bridge = self._download_bridge, None
        if bridge is not None:
            await bridge.close()

    async def close_downloads(self) -> None:
        """Terminal teardown: no bridge, no buffer, no pending cancel task."""
        await self.unbind_downloads()
        self._download_early.clear()
        self._downloads_closed = True
        await self._download_tasks.close()


__all__ = ["EARLY_MAX", "PageDownloadsMixin"]
