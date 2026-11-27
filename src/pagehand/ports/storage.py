"""Storage port — live browser cookie/web-storage/IDB/cache operations.

Why a dedicated port: the application owns the policy (bounds, origin checks,
carrier truth) while the adapter owns JavaScript and context calls. A page-level
port would mix both and make the storage tool untestable without Playwright.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from pagehand.domain.state import Cookie
from pagehand.ports.browser import PageHandle


class StorageOps(Protocol):
    async def cookies(self, page: PageHandle) -> tuple[Cookie, ...]: ...

    async def add_cookies(self, page: PageHandle, cookies: tuple[Cookie, ...]) -> None: ...

    async def delete_cookies(
        self,
        page: PageHandle,
        *,
        name: str,
        domain: str | None = None,
        path: str | None = None,
    ) -> int: ...

    async def clear_cookies(self, page: PageHandle) -> int: ...

    async def storage_items(
        self, page: PageHandle, *, kind: str, origin: str
    ) -> Mapping[str, str]: ...

    async def storage_set(
        self, page: PageHandle, *, kind: str, origin: str, key: str, value: str
    ) -> None: ...

    async def storage_delete(
        self, page: PageHandle, *, kind: str, origin: str, key: str
    ) -> bool: ...

    async def storage_clear(self, page: PageHandle, *, kind: str, origin: str) -> int: ...

    async def idb_list(self, page: PageHandle, *, origin: str) -> tuple[dict[str, object], ...]: ...

    async def idb_stores(self, page: PageHandle, *, origin: str, db: str) -> tuple[str, ...]: ...

    async def idb_keys(
        self, page: PageHandle, *, origin: str, db: str, store: str, limit: int
    ) -> tuple[str, ...]: ...

    async def idb_get(
        self, page: PageHandle, *, origin: str, db: str, store: str, key: str
    ) -> object: ...

    async def idb_put(
        self, page: PageHandle, *, origin: str, db: str, store: str, key: str, value: object
    ) -> None: ...

    async def idb_delete(
        self, page: PageHandle, *, origin: str, db: str, store: str, key: str
    ) -> bool: ...

    async def cache_list(self, page: PageHandle, *, origin: str) -> tuple[str, ...]: ...

    async def cache_keys(
        self, page: PageHandle, *, origin: str, name: str, limit: int
    ) -> tuple[str, ...]: ...

    async def cache_delete(self, page: PageHandle, *, origin: str, name: str) -> bool: ...
