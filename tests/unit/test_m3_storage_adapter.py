"""Unit — Playwright storage adapter maps page results and fails closed."""

from __future__ import annotations

import pytest

from pagehand.adapters.playwright.storage import (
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
    PlaywrightStorageOps,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.state import Cookie


class StubPage:
    url = "https://app.test/"

    def __init__(self) -> None:
        self.cookie_rows: list[dict[str, object]] = [
            {"name": "sid", "value": "v", "domain": "app.test", "path": "/"},
            {"name": "csrf", "value": "c", "domain": "other.test", "path": "/x"},
        ]
        self.added: list[list[dict[str, object]]] = []
        self.cleared = 0
        self.results: dict[str, object] = {}
        self.calls: list[tuple[str, object]] = []

    async def cookies(self) -> list[dict[str, object]]:
        return list(self.cookie_rows)

    async def add_cookies(self, cookies: list[dict[str, object]]) -> None:
        self.added.append(cookies)

    async def clear_cookies(self) -> None:
        self.cleared += 1
        self.cookie_rows = []

    async def evaluate_arg(self, script: str, arg: object) -> object:
        self.calls.append((script, arg))
        return self.results.get(script, {})


def _error(exc: pytest.ExceptionInfo[PageHandError]) -> ErrorCode:
    return exc.value.code


async def test_cookies_and_cookie_mutations() -> None:
    ops = PlaywrightStorageOps()
    page = StubPage()
    cookies = await ops.cookies(page)  # type: ignore[arg-type]
    assert [cookie.name for cookie in cookies] == ["sid", "csrf"]
    await ops.add_cookies(
        page,
        (Cookie(name="new", value="x", domain="app.test"),),  # type: ignore[arg-type]
    )
    assert page.added[0][0]["name"] == "new"
    removed = await ops.delete_cookies(page, name="csrf")  # type: ignore[arg-type]
    assert removed == 1
    assert page.cleared == 1
    assert [item["name"] for item in page.added[-1]] == ["sid"]
    removed = await ops.delete_cookies(
        page,
        name="sid",
        domain="nope",
        path="/",  # type: ignore[arg-type]
    )
    assert removed == 0
    page.cookie_rows = [{"name": "sid", "value": "v", "domain": "app.test", "path": "/"}]
    assert await ops.clear_cookies(page) == 1  # type: ignore[arg-type]


async def test_web_storage_results_and_failures() -> None:
    ops = PlaywrightStorageOps()
    page = StubPage()
    page.results[READ_SCRIPT] = {"origin": "https://app.test", "items": {"k": "v"}}
    assert await ops.storage_items(page, kind="local", origin="https://app.test") == {"k": "v"}  # type: ignore[arg-type]
    page.results[READ_SCRIPT] = {"error": "origin_mismatch"}
    with pytest.raises(PageHandError) as exc:
        await ops.storage_items(page, kind="local", origin="https://other.test")  # type: ignore[arg-type]
    assert _error(exc) == ErrorCode.POLICY_BLOCKED

    page.results[SET_SCRIPT] = {"ok": True}
    await ops.storage_set(page, kind="local", origin="https://app.test", key="k", value="v")  # type: ignore[arg-type]
    page.results[SET_SCRIPT] = {"error": "unsupported"}
    with pytest.raises(PageHandError) as exc:
        await ops.storage_set(page, kind="local", origin="https://app.test", key="k", value="v")  # type: ignore[arg-type]
    assert _error(exc) == ErrorCode.IDB_EXPORT_UNSUPPORTED

    page.results[READ_SCRIPT] = {"items": {"k": "v"}}
    page.results[DELETE_SCRIPT] = {"ok": True}
    assert await ops.storage_delete(page, kind="local", origin="https://app.test", key="k") is True  # type: ignore[arg-type]
    page.results[READ_SCRIPT] = {"items": {}}
    assert await ops.storage_delete(page, kind="local", origin="https://app.test", key="k") is False  # type: ignore[arg-type]

    page.results[CLEAR_SCRIPT] = {"cleared": 3}
    assert await ops.storage_clear(page, kind="local", origin="https://app.test") == 3  # type: ignore[arg-type]
    page.results[CLEAR_SCRIPT] = {"cleared": "bad"}
    with pytest.raises(PageHandError) as exc:
        await ops.storage_clear(page, kind="local", origin="https://app.test")  # type: ignore[arg-type]
    assert _error(exc) == ErrorCode.STATE_CORRUPT


async def test_idb_methods_and_unsupported() -> None:
    ops = PlaywrightStorageOps()
    page = StubPage()
    page.results[IDB_LIST_SCRIPT] = {"databases": [{"name": "db", "version": 1}]}
    assert (await ops.idb_list(page, origin="https://app.test"))[0]["name"] == "db"  # type: ignore[arg-type]
    page.results[IDB_LIST_SCRIPT] = {"error": "unsupported"}
    with pytest.raises(PageHandError) as exc:
        await ops.idb_list(page, origin="https://app.test")  # type: ignore[arg-type]
    assert _error(exc) == ErrorCode.IDB_EXPORT_UNSUPPORTED

    page.results[IDB_STORES_SCRIPT] = {"stores": ["s"]}
    assert await ops.idb_stores(page, origin="https://app.test", db="db") == ("s",)  # type: ignore[arg-type]
    page.results[IDB_KEYS_SCRIPT] = {"keys": ["1"]}
    assert await ops.idb_keys(page, origin="https://app.test", db="db", store="s", limit=10) == (
        "1",
    )  # type: ignore[arg-type]
    page.results[IDB_GET_SCRIPT] = {"found": True, "value": {"a": 1}}
    assert await ops.idb_get(page, origin="https://app.test", db="db", store="s", key="1") == {
        "a": 1
    }  # type: ignore[arg-type]
    page.results[IDB_GET_SCRIPT] = {"found": False, "value": None}
    assert await ops.idb_get(page, origin="https://app.test", db="db", store="s", key="2") is None  # type: ignore[arg-type]
    page.results[IDB_PUT_SCRIPT] = {"ok": True}
    await ops.idb_put(page, origin="https://app.test", db="db", store="s", key="1", value={"a": 1})  # type: ignore[arg-type]
    page.results[IDB_DELETE_SCRIPT] = {"ok": True}
    assert (
        await ops.idb_delete(page, origin="https://app.test", db="db", store="s", key="1") is True
    )  # type: ignore[arg-type]
    page.results[IDB_KEYS_SCRIPT] = {"keys": "bad"}
    with pytest.raises(PageHandError) as exc:
        await ops.idb_keys(page, origin="https://app.test", db="db", store="s", limit=10)  # type: ignore[arg-type]
    assert _error(exc) == ErrorCode.STATE_CORRUPT


async def test_cache_methods_and_malformed_results() -> None:
    ops = PlaywrightStorageOps()
    page = StubPage()
    with pytest.raises(PageHandError) as exc:
        await ops.cache_list(page, origin="https://other.test")  # type: ignore[arg-type]
    assert _error(exc) == ErrorCode.POLICY_BLOCKED
    page.results[CACHE_LIST_SCRIPT] = {"names": ["c1"]}
    assert await ops.cache_list(page, origin="https://app.test") == ("c1",)  # type: ignore[arg-type]
    page.results[CACHE_KEYS_SCRIPT] = {"keys": ["https://app.test/a.js"]}
    assert await ops.cache_keys(page, origin="https://app.test", name="c1", limit=10) == (
        "https://app.test/a.js",
    )  # type: ignore[arg-type]
    page.results[CACHE_DELETE_SCRIPT] = {"deleted": True}
    assert await ops.cache_delete(page, origin="https://app.test", name="c1") is True  # type: ignore[arg-type]
    page.results[CACHE_DELETE_SCRIPT] = {"deleted": False}
    assert await ops.cache_delete(page, origin="https://app.test", name="c1") is False  # type: ignore[arg-type]
    page.results[CACHE_LIST_SCRIPT] = {"error": "unsupported"}
    with pytest.raises(PageHandError) as exc:
        await ops.cache_list(page, origin="https://app.test")  # type: ignore[arg-type]
    assert _error(exc) == ErrorCode.IDB_EXPORT_UNSUPPORTED
    page.results[CACHE_LIST_SCRIPT] = {"names": "bad"}
    with pytest.raises(PageHandError) as exc:
        await ops.cache_list(page, origin="https://app.test")  # type: ignore[arg-type]
    assert _error(exc) == ErrorCode.STATE_CORRUPT
    page.results[CACHE_DELETE_SCRIPT] = {"error": "other"}
    with pytest.raises(PageHandError) as exc:
        await ops.cache_delete(page, origin="https://app.test", name="c1")  # type: ignore[arg-type]
    assert _error(exc) == ErrorCode.STATE_CORRUPT
