"""Composition safety: default bootstrap cannot fake a browser."""

from __future__ import annotations

import pytest

from pagehand.composition import UnavailableBrowserDriver
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.browser import BrowserOptions


async def test_unavailable_driver_is_named() -> None:
    with pytest.raises(PageHandError) as exc:
        await UnavailableBrowserDriver().open_page(BrowserOptions())
    assert exc.value.code is ErrorCode.BROWSER_UNAVAILABLE
