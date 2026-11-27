"""Unavailable adapters — degraded real_io=false wiring with named failures."""

from __future__ import annotations

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.browser import BrowserOptions, PageHandle
from pagehand.ports.extractor import ExtractOptions, RawPage


class UnavailableBrowserDriver:
    async def open_page(self, options: BrowserOptions) -> PageHandle:
        raise PageHandError(
            ErrorCode.BROWSER_UNAVAILABLE,
            "real I/O is disabled and no browser driver was injected",
        )

    async def close(self) -> None:
        return None


class UnavailableExtractor:
    async def extract(self, page: PageHandle, options: ExtractOptions) -> RawPage:
        raise PageHandError(
            ErrorCode.PAGE_SNAPSHOT_FAILED,
            "real I/O is disabled and no extractor was injected",
        )
