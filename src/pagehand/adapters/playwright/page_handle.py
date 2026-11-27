"""Playwright page handle — DOM/actions/state for one context page.

Why separate from the launcher: the launcher owns browser/context lifecycle and
must stay under the file-size cap; the page handle owns the PageHandle contract.
"""

from __future__ import annotations

from typing import Any, cast

from pagehand.adapters.playwright.actions import NativeActions
from pagehand.adapters.playwright.cdp import CdpPool
from pagehand.adapters.playwright.dom import DomOps
from pagehand.adapters.playwright.frames import FrameRegistry
from pagehand.adapters.playwright.page_downloads import PageDownloadsMixin
from pagehand.adapters.playwright.page_routes import PageRouteMixin
from pagehand.adapters.playwright.page_state import PageStateMixin
from pagehand.adapters.playwright.primitives import (
    frame_name,
    frame_url,
    retry_after_header,
    wait_until,
)
from pagehand.adapters.playwright.rows import to_rows_raw
from pagehand.adapters.playwright.signature import (
    SignatureCounters,
    measure_signature,
)
from pagehand.domain.errors import map_exception
from pagehand.domain.model import Navigation
from pagehand.domain.readiness import WaitPolicy
from pagehand.domain.signature import PageSignature
from pagehand.ports.browser import (
    FrameRaw,
    RowsQuery,
    RowsRaw,
    ShadowCounts,
)
from pagehand.ports.clock import Clock
from pagehand.ports.ids import IdGenerator


class PlaywrightPage(PageRouteMixin, PageStateMixin, PageDownloadsMixin):
    def __init__(
        self,
        page: Any,
        clock: Clock,
        ids: IdGenerator,
        *,
        cdp_enabled: bool = True,
    ) -> None:
        self._page = page
        self._clock = clock
        self._ids = ids
        self._frames = FrameRegistry(page)
        self._cdp = CdpPool(self._frames, cdp_enabled)
        self._dom = DomOps(page, self._frames)
        self._actions = NativeActions(page, self._frames, self._cdp, clock, ids)
        self._counters = SignatureCounters()
        self._navigation_epoch = 0
        self._closed = False
        self._network: Any = None
        self._routes: Any = None
        # Registered unconditionally: a persistent profile can auto-download
        # before the session binds its sink; the mixin buffers and replays.
        self._install_downloads()
        install = getattr(page, "on", None)
        if callable(install):
            install("console", self._counters.on_console)
            install("pageerror", self._counters.on_page_error)

    async def page_signature(self) -> PageSignature:
        try:
            return await measure_signature(
                self._page,
                self._frames,
                self._counters,
                url=self.url,
                navigation_epoch=self._navigation_epoch,
            )
        except Exception as exc:
            raise map_exception(exc, context={"url": self.url}) from exc

    @property
    def url(self) -> str:
        return cast(str, self._page.url)

    async def title(self) -> str:
        return cast(str, await self._page.title())

    async def _navigation(self, action: Any, *, from_url: str = "") -> Navigation:
        started = self._clock.monotonic_ms()
        try:
            response = await action()
            status = int(response.status) if response is not None else 0
            retry_after = retry_after_header(response)
            self._navigation_epoch += 1
            navigation = Navigation(
                navigation_id=self._ids.navigation(),
                from_url=from_url,
                to_url=self.url,
                status=status,
                ready_state="complete",
                duration_ms=self._clock.monotonic_ms() - started,
                settled_by="load",
                retry_after=retry_after,
            )
            await self.apply_pending_local()
            return navigation
        except Exception as exc:
            raise map_exception(exc, context={"url": self.url}) from exc

    async def goto(self, url: str, wait: WaitPolicy) -> Navigation:
        return await self._navigation(
            lambda: self._page.goto(url, wait_until=wait_until(wait), timeout=wait.timeout_ms),
            from_url=self.url,
        )

    async def reload(self, wait: WaitPolicy) -> Navigation:
        return await self._navigation(
            lambda: self._page.reload(wait_until=wait_until(wait), timeout=wait.timeout_ms),
            from_url=self.url,
        )

    async def go_back(self, wait: WaitPolicy) -> Navigation:
        return await self._navigation(
            lambda: self._page.go_back(wait_until=wait_until(wait), timeout=wait.timeout_ms),
            from_url=self.url,
        )

    async def go_forward(self, wait: WaitPolicy) -> Navigation:
        return await self._navigation(
            lambda: self._page.go_forward(wait_until=wait_until(wait), timeout=wait.timeout_ms),
            from_url=self.url,
        )

    async def evaluate(self, script: str) -> object:
        try:
            return await self._page.evaluate(script)
        except Exception as exc:
            raise map_exception(exc, context={"url": self.url}) from exc

    async def evaluate_frames(self, script: str) -> list[FrameRaw]:
        results: list[FrameRaw] = []
        for frame_id, frame in self._frames.entries().items():
            parent_id = self._frames.parent_id(frame_id)
            try:
                raw = cast(dict[str, object], await frame.evaluate(script))
            except Exception as exc:
                results.append(
                    FrameRaw(
                        frame_id=frame_id,
                        url=frame_url(frame),
                        name=frame_name(frame),
                        parent_id=parent_id,
                        status="unavailable",
                        reason=str(exc)[:200],
                    )
                )
                continue
            results.append(
                FrameRaw(
                    frame_id=frame_id,
                    url=str(raw.get("url", frame_url(frame))),
                    name=frame_name(frame),
                    parent_id=parent_id,
                    raw=raw,
                )
            )
        return results

    async def shadow_counts(self) -> ShadowCounts:
        try:
            return await self._cdp.shadow_counts()
        except Exception as exc:
            raise map_exception(exc, context={"probe": "shadow"}) from exc

    async def click(
        self, selector: str, *, wait_for_navigation: bool = False, frame_id: str = "f0"
    ) -> Navigation | None:
        return await self._actions.click(
            selector, wait_for_navigation=wait_for_navigation, frame_id=frame_id
        )

    async def fill(self, selector: str, value: str, *, frame_id: str = "f0") -> None:
        await self._actions.fill(selector, value, frame_id=frame_id)

    async def press(self, key: str) -> None:
        await self._actions.press(key)

    async def scroll(self, delta_y: int) -> None:
        await self._actions.scroll(delta_y)

    async def select(self, selector: str, value: str, *, frame_id: str = "f0") -> None:
        await self._actions.select(selector, value, frame_id=frame_id)

    async def check(self, selector: str, *, frame_id: str = "f0") -> None:
        await self._actions.check(selector, frame_id=frame_id)

    async def uncheck(self, selector: str, *, frame_id: str = "f0") -> None:
        await self._actions.uncheck(selector, frame_id=frame_id)

    async def hover(self, selector: str, *, frame_id: str = "f0") -> None:
        await self._actions.hover(selector, frame_id=frame_id)

    async def upload(self, selector: str, path: str, *, frame_id: str = "f0") -> None:
        await self._actions.upload(selector, path, frame_id=frame_id)

    async def dialog(self, action: str, prompt_text: str | None = None) -> None:
        try:
            if action == "accept":
                await self._page.on("dialog", lambda dialog: dialog.accept(prompt_text))
            else:
                await self._page.on("dialog", lambda dialog: dialog.dismiss())
        except Exception as exc:
            raise map_exception(exc, context={"dialog": action}) from exc

    async def extract_table(
        self,
        root: str,
        row: str,
        fields: list[dict[str, str]],
        *,
        frame_id: str = "f0",
    ) -> list[dict[str, str]]:
        return await self._dom.extract_table(root, row, fields, frame_id)

    async def extract_rows(self, query: RowsQuery, *, frame_id: str = "f0") -> RowsRaw:
        return to_rows_raw(await self._dom.extract_rows(query, frame_id))

    async def mark_ids(self, mapping: dict[str, str], frame_id: str = "f0") -> None:
        await self._dom.mark_ids(mapping, frame_id)

    async def wait_for_selector(
        self, selector: str, timeout_ms: int, *, frame_id: str = "f0"
    ) -> None:
        try:
            await self._frames.get(frame_id).wait_for_selector(
                selector, state="visible", timeout=timeout_ms
            )
        except Exception as exc:
            raise map_exception(exc, context={"selector": selector}) from exc

    async def wait_for_text(self, text: str, timeout_ms: int, *, frame_id: str = "f0") -> None:
        try:
            locator = self._frames.get(frame_id).get_by_text(text, exact=False).first
            await locator.wait_for(state="visible", timeout=timeout_ms)
        except Exception as exc:
            raise map_exception(exc, context={"text": text}) from exc

    async def wait_for_url(self, pattern: str, timeout_ms: int) -> None:
        try:
            await self._page.wait_for_url(pattern, timeout=timeout_ms)
        except Exception as exc:
            raise map_exception(exc, context={"pattern": pattern}) from exc

    async def wait_for_network_idle(self, quiet_ms: int, timeout_ms: int) -> None:
        try:
            await self._page.wait_for_load_state("networkidle", timeout=timeout_ms)
        except Exception as exc:
            raise map_exception(exc, context={"quiet_ms": quiet_ms}) from exc

    async def wait_for_mutation(self, timeout_ms: int) -> None:
        await self._dom.wait_for_mutation(timeout_ms)

    async def screenshot(self, *, full_page: bool = False) -> bytes:
        try:
            return cast(bytes, await self._page.screenshot(full_page=full_page))
        except Exception as exc:
            raise map_exception(exc) from exc

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        # Stop forwarding downloads before the browser callback surface dies.
        await self.unbind_downloads()
        await self.close_downloads()
        routes, self._routes = self._routes, None
        if routes is not None:
            unbind = getattr(routes, "unbind", None)
            if callable(unbind):
                unbind()
            await routes.close()
        bridge, self._network = self._network, None
        if bridge is not None:
            # Stop browser callbacks synchronously; close() then drains tasks.
            unbind = getattr(bridge, "unbind", None)
            if callable(unbind):
                unbind()
            await bridge.close()
        try:
            await self._page.close()
            context = getattr(self._page, "context", None)
            if context is not None:
                await context.close()
        except Exception as exc:
            raise map_exception(exc) from exc
