"""Playwright launcher — persistent or ephemeral context lifecycle.

Why: `launch_persistent_context(user_data_dir=profile home)` is the only honest
persistent mode; an ephemeral context must never pretend to carry IndexedDB.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pagehand.adapters.fs.secure_file import default_secure_file
from pagehand.adapters.playwright.page_handle import PlaywrightPage
from pagehand.domain.errors import ErrorCode, PageHandError, map_exception
from pagehand.domain.secure_file import FileKind
from pagehand.ports.browser import BrowserOptions
from pagehand.ports.clock import Clock
from pagehand.ports.ids import IdGenerator
from pagehand.ports.secure_file import SecureFile


def _context_kwargs(options: BrowserOptions, viewport: dict[str, int]) -> dict[str, object]:
    """The one Playwright context-option projection.

    Only ``proxy``/``http_credentials``/``client_certificates`` are added from
    the profile transport policy. TLS verification is never disabled and no
    insecure engine flag is ever set (A16/T-882); ``tls_min_version`` documents
    the engine floor (Chromium 1.2) instead of pretending Playwright exposes it.
    """
    kwargs: dict[str, object] = {
        "viewport": viewport,
        "locale": options.locale,
        "timezone_id": options.timezone,
        # Explicit: the engine default is ``true``, so omitting the field would
        # accept downloads for a profile with no capture tool (ARCH §4.1).
        "accept_downloads": options.accept_downloads,
    }
    if options.proxy:
        kwargs["proxy"] = dict(options.proxy)
    if options.http_credentials:
        kwargs["http_credentials"] = dict(options.http_credentials)
    if options.client_certificates:
        kwargs["client_certificates"] = [dict(item) for item in options.client_certificates]
    return kwargs


class PlaywrightDriver:
    def __init__(
        self,
        clock: Clock,
        ids: IdGenerator,
        *,
        secure: SecureFile | None = None,
    ) -> None:
        self._clock = clock
        self._ids = ids
        self._secure = secure or default_secure_file()
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None

    async def open_page(self, options: BrowserOptions) -> PlaywrightPage:
        try:
            from playwright.async_api import async_playwright

            self._playwright = await async_playwright().start()
            engine = getattr(self._playwright, options.engine)
            viewport = {
                "width": options.viewport.width,
                "height": options.viewport.height,
            }
            if options.persistent:
                page = await self._open_persistent(engine, options, viewport=viewport)
            else:
                self._browser = await engine.launch(headless=options.headless)
                self._context = await self._browser.new_context(
                    **_context_kwargs(options, viewport)
                )
                page = await self._context.new_page()
            return PlaywrightPage(page, self._clock, self._ids, cdp_enabled=options.cdp_fallback)
        except PageHandError:
            raise
        except Exception as exc:
            raise map_exception(exc, context={"engine": options.engine}) from exc

    async def _open_persistent(
        self, engine: Any, options: BrowserOptions, *, viewport: dict[str, int]
    ) -> Any:
        directory = options.user_data_dir.strip()
        if not directory:
            raise PageHandError(
                ErrorCode.CONFIG_INVALID,
                "persistent context requires a profile home directory",
                details={"param": "user_data_dir", "context_mode": "persistent"},
            )
        root = Path(directory)
        self._secure.harden(root, FileKind.DIR)
        kwargs = _context_kwargs(options, viewport)
        downloads = options.downloads_path.strip()
        if downloads:
            # Only the persistent entry point supports a staging directory: the
            # engine writes the body inside the jail before any PageHand copy.
            kwargs["downloads_path"] = downloads
        self._context = await engine.launch_persistent_context(
            str(root),
            headless=options.headless,
            **kwargs,
        )
        existing = getattr(self._context, "pages", [])
        if existing:
            return existing[0]
        return await self._context.new_page()

    async def close(self) -> None:
        """Close context → browser → playwright; persistent mode has no browser."""
        context, browser, playwright = self._context, self._browser, self._playwright
        self._context = None
        self._browser = None
        self._playwright = None
        failure: BaseException | None = None
        for closer in (
            getattr(context, "close", None),
            getattr(browser, "close", None),
            getattr(playwright, "stop", None),
        ):
            if closer is None:
                continue
            try:
                await closer()
            except Exception as exc:  # one mapper at the adapter boundary
                if failure is None:
                    failure = exc
        if failure is not None:
            raise map_exception(failure) from failure
