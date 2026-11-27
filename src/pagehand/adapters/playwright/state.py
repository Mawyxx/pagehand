"""Playwright state capture — storage_state plus honest IDB/cache carrier truth.

Why: `storage_state` carries cookies and localStorage only. IndexedDB and
CacheStorage are owned by a persistent context (`user_data_dir`); an ephemeral
profile must report `carrier=unsupported` instead of pretending portability.
Session storage is read for live merge and never written to the vault (T-214).
"""

from __future__ import annotations

from collections.abc import Mapping
from urllib.parse import urlsplit

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.state import (
    DEFAULT_VALUE_BYTES,
    UNSUPPORTED_REASON,
    Carrier,
    CarrierState,
    Cookie,
    OriginStorage,
    StorageState,
    bound_items,
    bound_names,
    carrier_for_mode,
    cookie_from_payload,
    cookie_payload,
)
from pagehand.ports.browser import PageHandle

SESSION_SCRIPT = (
    "() => { const items = {}; for (let i = 0; i < sessionStorage.length; i += 1) {"
    " const key = sessionStorage.key(i); items[key] = sessionStorage.getItem(key); }"
    " return { origin: location.origin, items }; }"
)
IDB_SCRIPT = (
    "async () => { try {"
    " if (!self.indexedDB || !indexedDB.databases) return null;"
    " const dbs = await indexedDB.databases();"
    " return dbs; } catch (e) { return null; } }"
)
CACHE_SCRIPT = "() => (self.caches ? caches.keys() : [])"
_OPAQUE_SCHEMES = frozenset({"", "about", "data", "blob", "javascript", "file"})
OPAQUE_ORIGIN_REASON = "opaque origin has no sessionStorage/IndexedDB/CacheStorage"


def opaque_origin(url: str) -> bool:
    """A blank/data/blob page has no storage area; touching it throws SecurityError."""
    parts = urlsplit(url)
    return parts.scheme.lower() in _OPAQUE_SCHEMES or parts.netloc in {"", "null"}


def _mapping(raw: object, field_name: str) -> Mapping[str, object]:
    if not isinstance(raw, Mapping):
        raise PageHandError(
            ErrorCode.STATE_CORRUPT,
            "browser storage_state has an unexpected shape",
            details={"field": field_name},
        )
    return raw


def _name_of(item: object) -> str:
    name = item.get("name") if isinstance(item, Mapping) else item
    if not isinstance(name, str):
        raise PageHandError(ErrorCode.STATE_CORRUPT, "storage carrier name is not a string")
    return name


class PlaywrightStateCapture:
    async def capture(self, page: PageHandle, *, carrier: Carrier) -> StorageState:
        raw = _mapping(await page.storage_state(), "storage_state")
        cookies = self._cookies(raw.get("cookies", []))
        origins = self._origins(raw.get("origins", []))
        opaque = opaque_origin(page.url)
        origin, session = ("", {}) if opaque else await self._session_storage(page)
        merged_origins = self._with_session(origins, origin, session)
        idb, caches = await self._carriers(page, carrier, opaque=opaque)
        return StorageState(
            cookies=cookies,
            origins=merged_origins,
            idb=idb,
            caches=caches,
            oversized_values=self._oversized(merged_origins),
        )

    async def restore(
        self, page: PageHandle, state: StorageState, *, navigate: bool = True
    ) -> None:
        payload = {
            "cookies": [cookie_payload(cookie) for cookie in state.cookies],
            "origins": [
                {"origin": item.origin, "localStorage": dict(item.local)} for item in state.origins
            ],
        }
        await page.restore_state(payload, navigate=navigate)

    def _cookies(self, raw: object) -> tuple[Cookie, ...]:
        if not isinstance(raw, list):
            raise PageHandError(ErrorCode.STATE_CORRUPT, "cookies are not a list")
        cookies: list[Cookie] = []
        for item in raw:
            cookies.append(cookie_from_payload(_mapping(item, "cookie")))
        return tuple(cookies)

    def _origins(self, raw: object) -> list[OriginStorage]:
        if not isinstance(raw, list):
            raise PageHandError(ErrorCode.STATE_CORRUPT, "origins are not a list")
        origins: list[OriginStorage] = []
        for item in raw:
            entry = _mapping(item, "origin")
            origin = entry.get("origin")
            if not isinstance(origin, str) or not origin:
                raise PageHandError(ErrorCode.STATE_CORRUPT, "origin is not a string")
            local = entry.get("localStorage", {})
            if not isinstance(local, Mapping) and not isinstance(local, list):
                raise PageHandError(ErrorCode.STATE_CORRUPT, "localStorage is not an object")
            pairs = self._entries(local)
            bounded, _flag = bound_items(pairs, kind="local_storage")
            origins.append(OriginStorage(origin=origin, local=bounded, session={}))
        return origins

    @staticmethod
    def _entries(local: Mapping[str, object] | list[object]) -> list[tuple[str, str]]:
        pairs: list[tuple[str, str]] = []
        if isinstance(local, list):
            for item in local:
                if not isinstance(item, Mapping):
                    raise PageHandError(
                        ErrorCode.STATE_CORRUPT, "localStorage entry is not an object"
                    )
                key = item.get("name")
                value = item.get("value")
                if not isinstance(key, str) or not isinstance(value, str):
                    raise PageHandError(
                        ErrorCode.STATE_CORRUPT, "localStorage entry is not a string pair"
                    )
                pairs.append((key, value))
            return pairs
        for key, value in local.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise PageHandError(
                    ErrorCode.STATE_CORRUPT, "localStorage entry is not a string pair"
                )
            pairs.append((key, value))
        return pairs

    async def _session_storage(self, page: PageHandle) -> tuple[str, Mapping[str, str]]:
        raw = await page.evaluate(SESSION_SCRIPT)
        if not isinstance(raw, Mapping):
            raise PageHandError(ErrorCode.STATE_CORRUPT, "sessionStorage read failed")
        items = raw.get("items", {})
        if not isinstance(items, Mapping):
            raise PageHandError(ErrorCode.STATE_CORRUPT, "sessionStorage items are not an object")
        bounded, _flag = bound_items(
            [(str(key), str(value)) for key, value in items.items()], kind="session_storage"
        )
        origin = raw.get("origin", "")
        return (origin if isinstance(origin, str) else "", bounded)

    def _with_session(
        self, origins: list[OriginStorage], origin: str, items: Mapping[str, str]
    ) -> tuple[OriginStorage, ...]:
        if not origin:
            return tuple(origins)
        found = False
        updated: list[OriginStorage] = []
        for item in origins:
            if item.origin == origin:
                updated.append(OriginStorage(item.origin, item.local, dict(items)))
                found = True
            else:
                updated.append(item)
        if not found:
            updated.append(OriginStorage(origin, {}, dict(items)))
        return tuple(updated)

    async def _carriers(
        self, page: PageHandle, carrier: Carrier, *, opaque: bool = False
    ) -> tuple[CarrierState, CarrierState]:
        if carrier is not Carrier.PERSISTENT:
            unsupported = CarrierState(Carrier.UNSUPPORTED, (), UNSUPPORTED_REASON)
            return unsupported, unsupported
        if opaque:
            opaque_state = CarrierState(Carrier.UNSUPPORTED, (), OPAQUE_ORIGIN_REASON)
            return opaque_state, opaque_state
        idb = await self._names(page, IDB_SCRIPT, "indexed_db")
        caches = await self._names(page, CACHE_SCRIPT, "caches")
        return idb, caches

    async def _names(self, page: PageHandle, script: str, kind: str) -> CarrierState:
        raw = await page.evaluate(script)
        if raw is None:
            return CarrierState(Carrier.UNSUPPORTED, (), f"{kind} read is unsupported by engine")
        if not isinstance(raw, list):
            raise PageHandError(ErrorCode.STATE_CORRUPT, f"{kind} list is malformed")
        names = bound_names([_name_of(item) for item in raw], kind=kind)
        return CarrierState(Carrier.PERSISTENT, names)

    @staticmethod
    def _oversized(origins: tuple[OriginStorage, ...]) -> int:
        oversized = 0
        for origin in origins:
            for value in origin.local.values():
                if len(value.encode("utf-8")) > DEFAULT_VALUE_BYTES:
                    oversized += 1
        return oversized


def carrier_from_mode(context_mode: str) -> Carrier:
    return carrier_for_mode(context_mode)


__all__ = [
    "CACHE_SCRIPT",
    "IDB_SCRIPT",
    "SESSION_SCRIPT",
    "PlaywrightStateCapture",
    "carrier_from_mode",
]
