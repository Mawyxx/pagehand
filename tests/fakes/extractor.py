"""Fake extractor — returns the FakePage model, never adapter logic."""

from __future__ import annotations

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.browser import PageHandle
from pagehand.ports.extractor import ExtractOptions, RawPage
from tests.fakes.browser import FakePage


class FakeExtractor:
    async def extract(self, page: PageHandle, options: ExtractOptions) -> RawPage:
        if isinstance(page, FakePage):
            return page.raw_page(options)
        raise PageHandError(
            ErrorCode.PAGE_SNAPSHOT_FAILED,
            "FakeExtractor requires a FakePage",
        )
