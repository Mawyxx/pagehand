"""In-memory StorageOps fake — deterministic live storage without Playwright."""

from __future__ import annotations

from collections.abc import Mapping

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.state import Cookie
from pagehand.ports.browser import PageHandle


class FakeStorageOps:
    def __init__(self, *, origin: str = "https://app.test") -> None:
        self.origin = origin
        self.cookies_state: dict[tuple[str, str, str], Cookie] = {}
        self.local: dict[str, dict[str, str]] = {}
        self.session: dict[str, dict[str, str]] = {}
        self.idb: dict[str, dict[str, dict[str, object]]] = {}
        self.caches: dict[str, dict[str, str]] = {}
        self.unsupported = False

    def seed_cookie(self, cookie: Cookie) -> None:
        self.cookies_state[cookie.key()] = cookie

    def seed_local(self, origin: str, items: Mapping[str, str]) -> None:
        self.local[origin] = dict(items)

    def seed_session(self, origin: str, items: Mapping[str, str]) -> None:
        self.session[origin] = dict(items)

    async def cookies(self, page: PageHandle) -> tuple[Cookie, ...]:
        return tuple(sorted(self.cookies_state.values(), key=lambda item: item.key()))

    async def add_cookies(self, page: PageHandle, cookies: tuple[Cookie, ...]) -> None:
        for cookie in cookies:
            self.cookies_state[cookie.key()] = cookie

    async def delete_cookies(
        self,
        page: PageHandle,
        *,
        name: str,
        domain: str | None = None,
        path: str | None = None,
    ) -> int:
        keys = [
            key
            for key in self.cookies_state
            if key[0] == name
            and (domain is None or key[1] == domain)
            and (path is None or key[2] == path)
        ]
        for key in keys:
            del self.cookies_state[key]
        return len(keys)

    async def clear_cookies(self, page: PageHandle) -> int:
        count = len(self.cookies_state)
        self.cookies_state.clear()
        return count

    async def storage_items(self, page: PageHandle, *, kind: str, origin: str) -> Mapping[str, str]:
        if origin != self.origin:
            raise PageHandError(
                ErrorCode.POLICY_BLOCKED,
                "storage origin does not match the live page",
                details={"reason": "origin_mismatch"},
            )
        bucket = self.session if kind == "session" else self.local
        return dict(bucket.get(origin, {}))

    async def storage_set(
        self, page: PageHandle, *, kind: str, origin: str, key: str, value: str
    ) -> None:
        bucket = self.session if kind == "session" else self.local
        bucket.setdefault(origin, {})[key] = value

    async def storage_delete(self, page: PageHandle, *, kind: str, origin: str, key: str) -> bool:
        bucket = self.session if kind == "session" else self.local
        return bucket.get(origin, {}).pop(key, None) is not None

    async def storage_clear(self, page: PageHandle, *, kind: str, origin: str) -> int:
        bucket = self.session if kind == "session" else self.local
        count = len(bucket.get(origin, {}))
        bucket[origin] = {}
        return count

    def _require_carrier(self, origin: str | None = None) -> None:
        if origin is not None and origin != self.origin:
            raise PageHandError(
                ErrorCode.POLICY_BLOCKED,
                "storage origin does not match the live page",
                details={"reason": "origin_mismatch"},
            )
        if self.unsupported:
            raise PageHandError(
                ErrorCode.IDB_EXPORT_UNSUPPORTED,
                "the fake engine cannot carry IndexedDB",
                details={"reason": "unsupported"},
            )

    async def idb_list(self, page: PageHandle, *, origin: str) -> tuple[dict[str, object], ...]:
        self._require_carrier(origin)
        return tuple({"name": name, "version": 1} for name in sorted(self.idb))

    async def idb_stores(self, page: PageHandle, *, origin: str, db: str) -> tuple[str, ...]:
        self._require_carrier(origin)
        self._database(db)
        return tuple(sorted(self.idb[db]))

    async def idb_keys(
        self, page: PageHandle, *, origin: str, db: str, store: str, limit: int
    ) -> tuple[str, ...]:
        self._require_carrier(origin)
        return tuple(sorted(self._store(db, store))[:limit])

    async def idb_get(
        self, page: PageHandle, *, origin: str, db: str, store: str, key: str
    ) -> object:
        self._require_carrier(origin)
        return self._store(db, store).get(key)

    async def idb_put(
        self, page: PageHandle, *, origin: str, db: str, store: str, key: str, value: object
    ) -> None:
        self._require_carrier(origin)
        self._store(db, store)[key] = value

    async def idb_delete(
        self, page: PageHandle, *, origin: str, db: str, store: str, key: str
    ) -> bool:
        self._require_carrier(origin)
        return self._store(db, store).pop(key, None) is not None

    async def cache_list(self, page: PageHandle, *, origin: str) -> tuple[str, ...]:
        self._require_carrier(origin)
        return tuple(sorted(self.caches))

    async def cache_keys(
        self, page: PageHandle, *, origin: str, name: str, limit: int
    ) -> tuple[str, ...]:
        self._require_carrier(origin)
        self._cache(name)
        return tuple(sorted(self.caches[name])[:limit])

    async def cache_delete(self, page: PageHandle, *, origin: str, name: str) -> bool:
        self._require_carrier(origin)
        return self.caches.pop(name, None) is not None

    def _database(self, name: str) -> None:
        if name not in self.idb:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "indexedDB database does not exist",
                details={"db": name},
            )

    def _store(self, db: str, store: str) -> dict[str, object]:
        self._database(db)
        if store not in self.idb[db]:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "indexedDB object store does not exist",
                details={"db": db, "store": store},
            )
        return self.idb[db][store]

    def _cache(self, name: str) -> None:
        if name not in self.caches:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "cache does not exist",
                details={"name": name},
            )
