"""Playwright page state mixin — storage_state and explicit restore.

Why a mixin: the driver file is capped at 300 lines and the state methods are a
cohesive port concern. The mixin expects `self._page` (Playwright page) and
`self.url`, which `PlaywrightPage` owns.
"""

from __future__ import annotations

from typing import Any

from pagehand.domain.errors import ErrorCode, PageHandError, map_exception
from pagehand.domain.secret import origin_of_url

RESTORE_LOCAL_SCRIPT = (
    "(entries) => { Object.keys(entries).forEach((key) => {"
    " localStorage.setItem(key, String(entries[key])); }); }"
)


class PageStateMixin:
    _page: Any

    @property
    def url(self) -> str:
        raise NotImplementedError

    def _context(self) -> Any:
        context = getattr(self._page, "context", None)
        if context is None:
            raise PageHandError(
                ErrorCode.BROWSER_DEGRADED,
                "page has no browser context for state transfer",
                details={"probe": "state"},
            )
        return context

    async def storage_state(self) -> dict[str, object]:
        try:
            raw = await self._context().storage_state()
        except Exception as exc:
            raise map_exception(exc, context={"probe": "storage_state"}) from exc
        return raw if isinstance(raw, dict) else {}

    async def evaluate_arg(self, script: str, arg: object) -> object:
        try:
            return await self._page.evaluate(script, arg)
        except Exception as exc:
            raise map_exception(exc, context={"probe": "evaluate_arg"}) from exc

    async def cookies(self) -> list[dict[str, object]]:
        state = await self.storage_state()
        raw = state.get("cookies", [])
        return (
            [dict(item) for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
        )

    async def add_cookies(self, cookies: list[dict[str, object]]) -> None:
        if not cookies:
            return
        try:
            await self._context().add_cookies(cookies)
        except Exception as exc:
            raise map_exception(exc, context={"probe": "add_cookies"}) from exc

    async def clear_cookies(self) -> None:
        try:
            await self._context().clear_cookies()
        except Exception as exc:
            raise map_exception(exc, context={"probe": "clear_cookies"}) from exc

    async def restore_state(self, state: dict[str, object], *, navigate: bool = True) -> None:
        context = self._context()
        cookies = state.get("cookies")
        origins = state.get("origins")
        try:
            if isinstance(cookies, list):
                await context.add_cookies(cookies)
            if isinstance(origins, list):
                await self._restore_local(origins, navigate=navigate)
        except Exception as exc:
            raise map_exception(exc, context={"probe": "restore_state"}) from exc

    async def _restore_local(self, origins: list[object], *, navigate: bool) -> None:
        groups = _group_origins(origins)
        if navigate:
            await self._restore_all(groups)
        else:
            await self._defer_missing(groups)

    async def _restore_all(self, groups: dict[str, dict[str, str]]) -> None:
        original = self.url
        current = origin_of_url(original)
        changed = False
        for origin, entries in groups.items():
            if origin != current:
                await self._page.goto(origin, wait_until="domcontentloaded")
                changed = True
                current = origin
            await self._page.evaluate(RESTORE_LOCAL_SCRIPT, entries)
            self._pending_buckets().pop(origin, None)
        if changed and origin_of_url(original):
            await self._page.goto(original, wait_until="domcontentloaded")

    async def _defer_missing(self, groups: dict[str, dict[str, str]]) -> None:
        # A fresh page has no origin yet: keep the entries for the first
        # navigation instead of silently dropping them (T-403).
        current = origin_of_url(self.url)
        entries = groups.pop(current, None) if current else None
        if entries:
            await self._page.evaluate(RESTORE_LOCAL_SCRIPT, entries)
        pending = self._pending_buckets()
        for origin, bucket in groups.items():
            pending.setdefault(origin, {}).update(bucket)

    def _pending_buckets(self) -> dict[str, dict[str, str]]:
        """Origins restored with navigate=False, applied on the first matching goto."""
        pending = getattr(self, "_pending_local", None)
        if pending is None:
            pending = {}
            self._pending_local = pending
        return pending

    async def apply_pending_local(self) -> None:
        current = origin_of_url(self.url)
        if not current:
            return
        entries = self._pending_buckets().pop(current, None)
        if entries:
            await self._page.evaluate(RESTORE_LOCAL_SCRIPT, entries)


def _group_origins(origins: list[object]) -> dict[str, dict[str, str]]:
    groups: dict[str, dict[str, str]] = {}
    for item in origins:
        if not isinstance(item, dict):
            continue
        origin = item.get("origin")
        entries = item.get("localStorage")
        if not isinstance(origin, str) or not isinstance(entries, dict):
            continue
        if not origin.startswith(("http://", "https://")):
            continue
        bucket = groups.setdefault(origin, {})
        bucket.update({str(key): str(value) for key, value in entries.items()})
    return groups
