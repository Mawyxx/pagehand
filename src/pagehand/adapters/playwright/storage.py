"""Playwright storage adapter — cookies via the context, JS via evaluate_arg.

Why: parameter values travel as a distinct data argument, never interpolated
into script source (A18/B12). The adapter maps page results to domain objects
and leaves all bounds and origin policy to the application.
"""

from __future__ import annotations

from collections.abc import Mapping

from pagehand.adapters.playwright.storage_scripts import (
    CACHE_DELETE_SCRIPT,
    CACHE_KEYS_SCRIPT,
    CACHE_LIST_SCRIPT,
    CLEAR_SCRIPT,
    DELETE_SCRIPT,
    IDB_DELETE_SCRIPT,
    IDB_GET_SCRIPT,
    IDB_KEYS_SCRIPT,
    IDB_LIST_SCRIPT,
    IDB_PUT_SCRIPT,
    IDB_STORES_SCRIPT,
    READ_SCRIPT,
    SET_SCRIPT,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secret import origin_of_url
from pagehand.domain.state import (
    Cookie,
    cookie_from_payload,
    cookie_payload,
)
from pagehand.ports.browser import PageHandle


def _failed(result: object, *, unsupported: ErrorCode = ErrorCode.IDB_EXPORT_UNSUPPORTED) -> None:
    if not isinstance(result, Mapping):
        raise PageHandError(ErrorCode.STATE_CORRUPT, "storage adapter returned a non-object")
    marker = result.get("error")
    if marker == "origin_mismatch":
        raise PageHandError(
            ErrorCode.POLICY_BLOCKED,
            "storage origin does not match the live page",
            details={"reason": "origin_mismatch"},
        )
    if marker == "unsupported":
        raise PageHandError(
            unsupported,
            "the browser engine cannot carry this storage",
            details={"reason": "unsupported"},
        )
    if marker is not None:
        raise PageHandError(ErrorCode.STATE_CORRUPT, "storage adapter failed")


def _items(result: object) -> dict[str, str]:
    _failed(result)
    if not isinstance(result, Mapping):
        raise PageHandError(ErrorCode.STATE_CORRUPT, "storage items are malformed")
    items = result.get("items")
    if not isinstance(items, Mapping):
        raise PageHandError(ErrorCode.STATE_CORRUPT, "storage items are malformed")
    return {str(key): str(value) for key, value in items.items()}


class PlaywrightStorageOps:
    async def cookies(self, page: PageHandle) -> tuple[Cookie, ...]:
        raw = await page.cookies()
        return tuple(cookie_from_payload(item) for item in raw)

    async def add_cookies(self, page: PageHandle, cookies: tuple[Cookie, ...]) -> None:
        await page.add_cookies([cookie_payload(cookie) for cookie in cookies])

    async def delete_cookies(
        self, page: PageHandle, *, name: str, domain: str | None = None, path: str | None = None
    ) -> int:
        existing = await page.cookies()
        kept: list[dict[str, object]] = []
        removed = 0
        for item in existing:
            same = item.get("name") == name
            if domain is not None and item.get("domain") != domain:
                same = False
            if path is not None and item.get("path", "/") != path:
                same = False
            if same:
                removed += 1
            else:
                kept.append(item)
        if removed:
            await page.clear_cookies()
            await page.add_cookies(kept)
        return removed

    async def clear_cookies(self, page: PageHandle) -> int:
        count = len(await page.cookies())
        await page.clear_cookies()
        return count

    async def storage_items(self, page: PageHandle, *, kind: str, origin: str) -> Mapping[str, str]:
        return _items(await page.evaluate_arg(READ_SCRIPT, {"kind": kind, "origin": origin}))

    async def storage_set(
        self, page: PageHandle, *, kind: str, origin: str, key: str, value: str
    ) -> None:
        _failed(
            await page.evaluate_arg(
                SET_SCRIPT, {"kind": kind, "origin": origin, "key": key, "value": value}
            )
        )

    async def storage_delete(self, page: PageHandle, *, kind: str, origin: str, key: str) -> bool:
        before = await self.storage_items(page, kind=kind, origin=origin)
        _failed(
            await page.evaluate_arg(DELETE_SCRIPT, {"kind": kind, "origin": origin, "key": key})
        )
        return key in before

    async def storage_clear(self, page: PageHandle, *, kind: str, origin: str) -> int:
        result = await page.evaluate_arg(CLEAR_SCRIPT, {"kind": kind, "origin": origin})
        _failed(result)
        if not isinstance(result, Mapping):
            raise PageHandError(ErrorCode.STATE_CORRUPT, "storage clear result is malformed")
        raw = result.get("cleared", 0)
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise PageHandError(ErrorCode.STATE_CORRUPT, "storage clear result is malformed")
        return int(raw)

    async def idb_list(self, page: PageHandle, *, origin: str) -> tuple[dict[str, object], ...]:
        _check_origin(page, origin)
        result = await page.evaluate_arg(IDB_LIST_SCRIPT, {})
        _failed(result)
        if not isinstance(result, Mapping):
            raise PageHandError(ErrorCode.STATE_CORRUPT, "indexedDB list is malformed")
        raw = result.get("databases", [])
        if not isinstance(raw, list):
            raise PageHandError(ErrorCode.STATE_CORRUPT, "indexedDB list is malformed")
        return tuple(dict(item) for item in raw if isinstance(item, Mapping))

    async def idb_stores(self, page: PageHandle, *, origin: str, db: str) -> tuple[str, ...]:
        _check_origin(page, origin)
        result = await page.evaluate_arg(IDB_STORES_SCRIPT, {"db": db})
        _failed(result)
        return _strings(result, "stores")

    async def idb_keys(
        self, page: PageHandle, *, origin: str, db: str, store: str, limit: int
    ) -> tuple[str, ...]:
        _check_origin(page, origin)
        result = await page.evaluate_arg(
            IDB_KEYS_SCRIPT, {"db": db, "store": store, "limit": limit}
        )
        _failed(result)
        return _strings(result, "keys")

    async def idb_get(
        self, page: PageHandle, *, origin: str, db: str, store: str, key: str
    ) -> object:
        _check_origin(page, origin)
        result = await page.evaluate_arg(IDB_GET_SCRIPT, {"db": db, "store": store, "key": key})
        _failed(result)
        if not isinstance(result, Mapping):
            raise PageHandError(ErrorCode.STATE_CORRUPT, "indexedDB get result is malformed")
        return result.get("value")

    async def idb_put(
        self, page: PageHandle, *, origin: str, db: str, store: str, key: str, value: object
    ) -> None:
        _check_origin(page, origin)
        result = await page.evaluate_arg(
            IDB_PUT_SCRIPT, {"db": db, "store": store, "key": key, "value": value}
        )
        _failed(result)

    async def idb_delete(
        self, page: PageHandle, *, origin: str, db: str, store: str, key: str
    ) -> bool:
        _check_origin(page, origin)
        result = await page.evaluate_arg(IDB_DELETE_SCRIPT, {"db": db, "store": store, "key": key})
        _failed(result)
        return True

    async def cache_list(self, page: PageHandle, *, origin: str) -> tuple[str, ...]:
        _check_origin(page, origin)
        result = await page.evaluate_arg(CACHE_LIST_SCRIPT, {})
        _failed(result)
        return _strings(result, "names")

    async def cache_keys(
        self, page: PageHandle, *, origin: str, name: str, limit: int
    ) -> tuple[str, ...]:
        _check_origin(page, origin)
        result = await page.evaluate_arg(CACHE_KEYS_SCRIPT, {"name": name, "limit": limit})
        _failed(result)
        return _strings(result, "keys")

    async def cache_delete(self, page: PageHandle, *, origin: str, name: str) -> bool:
        _check_origin(page, origin)
        result = await page.evaluate_arg(CACHE_DELETE_SCRIPT, {"name": name})
        _failed(result)
        if not isinstance(result, Mapping):
            raise PageHandError(ErrorCode.STATE_CORRUPT, "cache delete result is malformed")
        return bool(result.get("deleted", False))


def _strings(result: object, key: str) -> tuple[str, ...]:
    if not isinstance(result, Mapping):
        raise PageHandError(ErrorCode.STATE_CORRUPT, "storage result is malformed")
    raw = result.get(key, [])
    if not isinstance(raw, list):
        raise PageHandError(ErrorCode.STATE_CORRUPT, "storage list is malformed")
    return tuple(str(item) for item in raw)


def _check_origin(page: PageHandle, origin: str) -> str:
    actual = origin_of_url(page.url)
    if origin and actual and origin != actual:
        raise PageHandError(
            ErrorCode.POLICY_BLOCKED,
            "storage origin does not match the live page",
            details={"reason": "origin_mismatch", "origin": origin},
        )
    return origin or actual
