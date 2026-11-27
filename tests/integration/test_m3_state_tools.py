"""M3-S3 integration — page_storage over live and persisted state."""

from __future__ import annotations

import os
from pathlib import Path

from pagehand.application.collect import CollectService
from pagehand.application.session import SessionRegistry
from pagehand.composition import App, build_app
from pagehand.config import Config, Toolset
from pagehand.domain.errors import ErrorCode
from pagehand.domain.state import Cookie
from pagehand.interfaces.mcp.contract import ToolResult
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper, SeqIdGenerator
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.secrets import FakePassphrase, FakeSecretSource
from tests.fakes.storage import FakeStorageOps

ORIGIN = "https://app.test"


def _cookie(name: str, value: str) -> dict[str, object]:
    return {
        "name": name,
        "value": value,
        "domain": "app.test",
        "path": "/",
        "expires": -1,
        "httpOnly": False,
        "secure": False,
        "sameSite": "Lax",
    }


def _page() -> FakePage:
    return FakePage(
        url=f"{ORIGIN}/home",
        cookies_state=[_cookie("sid", "live-cookie")],
        local_storage={ORIGIN: {"theme": "dark"}},
        session_storage={"draft": "tab-only"},
        idb_names=["app-db"],
        cache_names=["app-cache"],
    )


async def _app(
    tmp_path: Path,
    *,
    context_mode: str = "ephemeral",
    budget: int = 5 * 1024 * 1024,
) -> tuple[App, FakeStorageOps, FakePage, FakeClock]:
    clock = FakeClock()
    page = _page()
    ops = FakeStorageOps(origin=ORIGIN)
    ops.seed_cookie(Cookie(name="sid", value="live-cookie", domain="app.test", path="/"))
    ops.seed_local(ORIGIN, {"theme": "dark"})
    ops.seed_session(ORIGIN, {"draft": "tab-only"})
    ops.idb = {"app-db": {"items": {"1": {"title": "one"}}}}
    ops.caches = {"app-cache": {f"{ORIGIN}/a.js": "v1"}}
    config = Config(
        toolset=Toolset.STATE,
        real_io=False,
        durable_profiles=True,
        db_path=tmp_path / "pagehand.db",
        persistent_root=tmp_path / "profiles",
        state_bundle_root=tmp_path / "bundles",
        secret_root=tmp_path / "secrets",
        context_mode=context_mode,
        state_budget_bytes=budget,
    )
    app = await build_app(
        config,
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=ops,
        passphrase=FakePassphrase(),
        secret_source=FakeSecretSource(),
    )
    return app, ops, page, clock


def _error(result: ToolResult) -> str:
    assert result.ok is False
    error = result.error
    assert error is not None
    return str(error["code"])


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "p1"})
    assert opened.ok is True, opened.error
    return str(opened.data["session"]["session_id"])


async def _ensure(app: App, name: str) -> str:
    result = await app.tools.dispatch("page_profile", {"action": "ensure", "name": name})
    assert result.ok is True, result.error
    return str(result.data["profile"]["profile_id"])


async def test_cookie_round_trip_live(tmp_path: Path) -> None:
    app, _ops, page, _clock = await _app(tmp_path)
    try:
        session_id = await _open(app)
        listed = await app.tools.dispatch(
            "page_storage", {"action": "cookie_list", "session_id": session_id}
        )
        assert listed.ok is True, listed.error
        assert listed.data["cookies"][0]["value"] == "live-cookie"
        assert listed.data["live_source"] == "live"

        set_result = await app.tools.dispatch(
            "page_storage",
            {
                "action": "cookie_set",
                "session_id": session_id,
                "cookie": _cookie("csrf", "token-1"),
            },
        )
        assert set_result.ok is True, set_result.error
        assert set_result.data["cookie"]["name"] == "csrf"

        imported = await app.tools.dispatch(
            "page_storage",
            {
                "action": "cookie_import",
                "session_id": session_id,
                "cookies": [_cookie("extra", "e1"), _cookie("extra2", "e2")],
            },
        )
        assert imported.ok is True, imported.error
        assert imported.data["imported"] == 2

        deleted = await app.tools.dispatch(
            "page_storage", {"action": "cookie_delete", "session_id": session_id, "name": "csrf"}
        )
        assert deleted.ok is True and deleted.data["deleted"] == 1

        cleared = await app.tools.dispatch(
            "page_storage", {"action": "cookie_clear", "session_id": session_id}
        )
        assert cleared.data["deleted"] >= 1
        exported = await app.tools.dispatch(
            "page_storage", {"action": "cookie_export", "session_id": session_id}
        )
        assert exported.data["count"] == 0
    finally:
        await app.close()


async def test_local_and_session_storage_live(tmp_path: Path) -> None:
    app, _ops, _page, _clock = await _app(tmp_path)
    try:
        session_id = await _open(app)
        listed = await app.tools.dispatch(
            "page_storage", {"action": "storage_list", "session_id": session_id, "storage": "local"}
        )
        assert listed.data["items"] == {"theme": "dark"}
        session_list = await app.tools.dispatch(
            "page_storage",
            {"action": "storage_list", "session_id": session_id, "storage": "session"},
        )
        assert session_list.data["items"] == {"draft": "tab-only"}
        set_result = await app.tools.dispatch(
            "page_storage",
            {
                "action": "storage_set",
                "session_id": session_id,
                "storage": "session",
                "key": "draft2",
                "value": "x",
            },
        )
        assert set_result.ok is True, set_result.error
        got = await app.tools.dispatch(
            "page_storage",
            {
                "action": "storage_get",
                "session_id": session_id,
                "storage": "session",
                "key": "draft2",
            },
        )
        assert got.data["value"] == "x"
        deleted = await app.tools.dispatch(
            "page_storage",
            {
                "action": "storage_delete",
                "session_id": session_id,
                "storage": "session",
                "key": "draft2",
            },
        )
        assert deleted.data["deleted"] is True
        cleared = await app.tools.dispatch(
            "page_storage",
            {"action": "storage_clear", "session_id": session_id, "storage": "local"},
        )
        assert cleared.data["cleared"] == 1
    finally:
        await app.close()


async def test_persisted_storage_requires_origin_when_multiple(tmp_path: Path) -> None:
    app, _ops, _page, _clock = await _app(tmp_path)
    try:
        profile_id = await _ensure(app, "disk")
        await app.tools.dispatch(
            "page_storage",
            {
                "action": "storage_set",
                "profile_id": profile_id,
                "origin": ORIGIN,
                "key": "token",
                "value": "v1",
            },
        )
        got = await app.tools.dispatch(
            "page_storage",
            {"action": "storage_get", "profile_id": profile_id, "origin": ORIGIN, "key": "token"},
        )
        assert got.data["value"] == "v1"
        assert got.data["live_source"] == "persisted"
        no_origin = await app.tools.dispatch(
            "page_storage", {"action": "storage_get", "profile_id": profile_id, "key": "token"}
        )
        assert no_origin.ok is True
        assert no_origin.data["value"] == "v1"
        session_only = await app.tools.dispatch(
            "page_storage",
            {"action": "storage_list", "profile_id": profile_id, "storage": "session"},
        )
        assert _error(session_only) == ErrorCode.TOOL_ACTION_INVALID
    finally:
        await app.close()


async def test_ephemeral_idb_and_cache_are_named_unsupported(tmp_path: Path) -> None:
    app, _ops, _page, _clock = await _app(tmp_path)
    try:
        session_id = await _open(app)
        for action in ("idb_list", "cache_list"):
            result = await app.tools.dispatch(
                "page_storage", {"action": action, "session_id": session_id}
            )
            assert _error(result) == ErrorCode.IDB_EXPORT_UNSUPPORTED
        closed = await app.tools.dispatch(
            "page_storage",
            {"action": "idb_list", "profile_id": "p1", "allow_persisted": True},
        )
        assert _error(closed) == ErrorCode.IDB_EXPORT_UNSUPPORTED
    finally:
        await app.close()


async def test_persistent_idb_and_cache_round_trip(tmp_path: Path) -> None:
    app, _ops, _page, _clock = await _app(tmp_path, context_mode="persistent")
    try:
        session_id = await _open(app)
        listed = await app.tools.dispatch(
            "page_storage", {"action": "idb_list", "session_id": session_id}
        )
        assert listed.data["databases"] == [{"name": "app-db", "version": 1}]
        stores = await app.tools.dispatch(
            "page_storage", {"action": "idb_store_list", "session_id": session_id, "db": "app-db"}
        )
        assert stores.data["stores"] == ["items"]
        keys = await app.tools.dispatch(
            "page_storage",
            {
                "action": "idb_keys",
                "session_id": session_id,
                "db": "app-db",
                "store": "items",
                "limit": 10,
            },
        )
        assert keys.data["keys"] == ["1"]
        got = await app.tools.dispatch(
            "page_storage",
            {
                "action": "idb_get",
                "session_id": session_id,
                "db": "app-db",
                "store": "items",
                "key": "1",
            },
        )
        assert got.data["value"] == {"title": "one"}
        put = await app.tools.dispatch(
            "page_storage",
            {
                "action": "idb_put",
                "session_id": session_id,
                "db": "app-db",
                "store": "items",
                "key": "2",
                "value": {"title": "two"},
            },
        )
        assert put.data["written"] is True
        deleted = await app.tools.dispatch(
            "page_storage",
            {
                "action": "idb_delete",
                "session_id": session_id,
                "db": "app-db",
                "store": "items",
                "key": "2",
            },
        )
        assert deleted.data["deleted"] is True
        caches = await app.tools.dispatch(
            "page_storage", {"action": "cache_list", "session_id": session_id}
        )
        assert caches.data["caches"] == ["app-cache"]
        cache_keys = await app.tools.dispatch(
            "page_storage",
            {"action": "cache_keys", "session_id": session_id, "name": "app-cache", "limit": 10},
        )
        assert cache_keys.data["keys"] == [f"{ORIGIN}/a.js"]
        removed = await app.tools.dispatch(
            "page_storage",
            {"action": "cache_delete", "session_id": session_id, "name": "app-cache"},
        )
        assert removed.data["deleted"] is True
    finally:
        await app.close()


async def test_state_export_import_and_prune_through_storage(tmp_path: Path) -> None:
    app, _ops, _page, _clock = await _app(tmp_path)
    try:
        session_id = await _open(app)
        await app.tools.dispatch("page_session", {"action": "checkpoint", "session_id": session_id})
        exported = await app.tools.dispatch(
            "page_storage",
            {"action": "state_export", "session_id": session_id},
        )
        assert exported.ok is True, exported.error
        ref = Path(str(exported.data["bundle"])).name
        imported = await app.tools.dispatch(
            "page_storage",
            {"action": "state_import", "bundle": ref, "name": "imported"},
        )
        assert imported.ok is True, imported.error
        pruned = await app.tools.dispatch(
            "page_storage",
            {
                "action": "state_prune",
                "profile_id": imported.data["profile"]["profile_id"],
                "origins": [ORIGIN],
                "carriers": ["idb"],
            },
        )
        assert pruned.ok is True, pruned.error
        assert pruned.data["checkpoint_seq"] >= 1
    finally:
        await app.close()


async def test_budget_breach_carries_breakdown(tmp_path: Path) -> None:
    app, _ops, _page, _clock = await _app(tmp_path, budget=400)
    try:
        profile_id = await _ensure(app, "small")
        seeded = await app.tools.dispatch(
            "page_storage",
            {"action": "cookie_set", "profile_id": profile_id, "cookie": _cookie("sid", "v")},
        )
        assert seeded.ok is True, seeded.error
        first = await app.tools.dispatch(
            "page_storage",
            {
                "action": "storage_set",
                "profile_id": profile_id,
                "origin": ORIGIN,
                "key": "big",
                "value": os.urandom(2_000).hex(),
            },
        )
        assert _error(first) == ErrorCode.STORAGE_TOO_LARGE
        assert "breakdown" in first.error["details"]
        assert set(first.error["details"]["breakdown"]) == {
            "cookies",
            "local_storage",
            "indexed_db",
            "caches",
        }
    finally:
        await app.close()


class _Extracts:
    def __init__(self) -> None:
        self.calls = 0

    async def extract(self, *_args: object, **_kwargs: object) -> dict[str, object]:
        self.calls += 1
        return {"rows": [{"values": {"title": f"row-{self.calls}"}}]}


class _Actions:
    def __init__(self) -> None:
        self.clicks = 0

    async def click_selector(self, *_args: object, **_kwargs: object) -> bool:
        self.clicks += 1
        return True


class _Auth:
    async def check(self, _session: object) -> None:
        from pagehand.domain.errors import PageHandError

        raise PageHandError(ErrorCode.AUTH_REQUIRED, "challenge between pages")


async def test_t389_stale_auth_stops_before_the_next_click() -> None:
    driver = FakeBrowserDriver(FakePage(url="https://app.test/"))
    registry = SessionRegistry(driver, FakeClock(), SeqIdGenerator())
    session = await registry.open(profile_id="p1")
    extracts = _Extracts()
    actions = _Actions()
    service = CollectService(extracts, actions, None, auth=_Auth())  # type: ignore[arg-type]
    payload = await service.collect(session, {"kind": "list"}, next_spec="a.next", max_pages=3)
    assert payload["stop_reason"] == "auth_required"
    assert payload["status"] == "failed"
    assert extracts.calls == 1
    assert actions.clicks == 1
