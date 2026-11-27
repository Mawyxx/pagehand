"""Native-first page actions with a per-frame CDP fallback (Playwright → CDP)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from pagehand.adapters.playwright.cdp import CdpFallback
from pagehand.adapters.playwright.frames import FrameRegistry
from pagehand.domain.errors import map_exception
from pagehand.domain.model import Navigation
from pagehand.ports.clock import Clock
from pagehand.ports.ids import IdGenerator

FallbackAction = Callable[[CdpFallback], Awaitable[None]]


class CdpSource(Protocol):
    async def get(self, frame_id: str) -> CdpFallback: ...


class NativeActions:
    def __init__(
        self,
        page: Any,
        frames: FrameRegistry,
        cdp: CdpSource,
        clock: Clock,
        ids: IdGenerator,
        timeout_ms: int = 30_000,
    ) -> None:
        self._page = page
        self._frames = frames
        self._cdp = cdp
        self._clock = clock
        self._ids = ids
        self._timeout_ms = timeout_ms

    async def click(
        self, selector: str, *, wait_for_navigation: bool = False, frame_id: str = "f0"
    ) -> Navigation | None:
        target = self._frames.get(frame_id)
        before = self._page.url
        started = self._clock.monotonic_ms()
        try:
            await target.locator(selector).first.click()
        except Exception as exc:
            await self._fallback(
                exc,
                lambda cdp: cdp.click(selector),
                {"selector": selector, "frame_id": frame_id},
                frame_id,
            )
        if not wait_for_navigation:
            return None
        await self._await_load(target)
        return Navigation(
            navigation_id=self._ids.navigation(),
            from_url=before,
            to_url=self._page.url,
            status=0,
            duration_ms=self._clock.monotonic_ms() - started,
        )

    async def fill(self, selector: str, value: str, *, frame_id: str = "f0") -> None:
        target = self._frames.get(frame_id)
        try:
            await target.locator(selector).first.fill(value)
        except Exception as exc:
            await self._fallback(
                exc,
                lambda cdp: cdp.fill(selector, value),
                {"selector": selector, "frame_id": frame_id},
                frame_id,
            )

    async def select(self, selector: str, value: str, *, frame_id: str = "f0") -> None:
        target = self._frames.get(frame_id)
        try:
            await target.locator(selector).first.select_option(value)
        except Exception as exc:
            await self._fallback(
                exc,
                lambda cdp: cdp.select(selector, value),
                {"selector": selector, "frame_id": frame_id},
                frame_id,
            )

    async def check(self, selector: str, *, frame_id: str = "f0") -> None:
        target = self._frames.get(frame_id)
        try:
            await target.locator(selector).first.check()
        except Exception as exc:
            await self._fallback(
                exc,
                lambda cdp: cdp.check(selector, True),
                {"selector": selector, "frame_id": frame_id},
                frame_id,
            )

    async def uncheck(self, selector: str, *, frame_id: str = "f0") -> None:
        target = self._frames.get(frame_id)
        try:
            await target.locator(selector).first.uncheck()
        except Exception as exc:
            await self._fallback(
                exc,
                lambda cdp: cdp.check(selector, False),
                {"selector": selector, "frame_id": frame_id},
                frame_id,
            )

    async def hover(self, selector: str, *, frame_id: str = "f0") -> None:
        target = self._frames.get(frame_id)
        try:
            await target.locator(selector).first.hover()
        except Exception as exc:
            await self._fallback(
                exc,
                lambda cdp: cdp.hover(selector),
                {"selector": selector, "frame_id": frame_id},
                frame_id,
            )

    async def upload(self, selector: str, path: str, *, frame_id: str = "f0") -> None:
        target = self._frames.get(frame_id)
        try:
            await target.locator(selector).first.set_input_files(path)
        except Exception as exc:
            await self._fallback(
                exc,
                lambda cdp: cdp.upload(selector, path),
                {"selector": selector, "frame_id": frame_id},
                frame_id,
            )

    async def press(self, key: str) -> None:
        try:
            await self._page.keyboard.press(key)
        except Exception as exc:
            await self._fallback(exc, lambda cdp: cdp.press(key), {"key": key}, "f0")

    async def scroll(self, delta_y: int) -> None:
        try:
            await self._page.mouse.wheel(0, delta_y)
        except Exception as exc:
            await self._fallback(exc, lambda cdp: cdp.scroll(delta_y), {"delta_y": delta_y}, "f0")

    async def _await_load(self, target: Any) -> None:
        try:
            await target.wait_for_load_state("load", timeout=self._timeout_ms)
        except Exception as exc:
            raise map_exception(exc, context={"wait": "load"}) from exc

    async def _fallback(
        self,
        native_exc: BaseException,
        action: FallbackAction,
        context: dict[str, object],
        frame_id: str,
    ) -> None:
        fallback = await self._cdp.get(frame_id)
        if not fallback.available:
            raise map_exception(native_exc, context=context) from native_exc
        try:
            await action(fallback)
        except Exception as fallback_exc:
            raise map_exception(native_exc, context=context) from fallback_exc
