"""Unit — state tool edge paths (persisted direction, bounds, carrier truth)."""

from __future__ import annotations

from pathlib import Path

from pagehand.composition import App, build_app
from pagehand.config import Config, Toolset
from pagehand.domain.checkpoint import Checkpoint
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.state import Carrier, CarrierState, Cookie, OriginStorage, StorageState
from pagehand.interfaces.mcp.contract import ToolResult
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.secrets import FakePassphrase, FakeSecretSource
from tests.fakes.storage import FakeStorageOps

ORIGIN = "https://app.test"
OTHER = "https://other.test"


def _config(tmp_path: Path, *, persistent: bool = False, key_backend: str = "fake") -> Config:
    return Config(
        toolset=Toolset.STATE,
        real_io=False,
        durable_profiles=True,
        key_backend=key_backend,
        db_path=tmp_path / "pagehand.db",
        persistent_root=tmp_path / "profiles",
        state_bundle_root=tmp_path / "bundles",
        secret_root=tmp_path / "secrets",
        context_mode="persistent" if persistent else "ephemeral",
    )


async def _app(tmp_path: Path, *, persistent: bool = False, key_backend: str = "fake") -> App:
    clock = FakeClock()
    return await build_app(
        _config(tmp_path, persistent=persistent, key_backend=key_backend),
        driver=FakeBrowserDriver(FakePage(url=f"{ORIGIN}/home")),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend() if key_backend == "fake" else None,
        storage_ops=FakeStorageOps(origin=ORIGIN),
        passphrase=FakePassphrase(),
        secret_source=FakeSecretSource(),
    )


def _error(result: ToolResult) -> str:
    assert result.ok is False
    assert result.error is not None
    return str(result.error["code"])


async def _ensure(app: App, name: str) -> str:
    result = await app.tools.dispatch("page_profile", {"action": "ensure", "name": name})
    assert result.ok is True, result.error
    return str(result.data["profile"]["profile_id"])


def _seed(app: App, profile_id: str, state: StorageState) -> None:
    assert app.state is not None
    app.state.persist(
        profile_id,
        state,
        Checkpoint(seq=1, at_ms=1, last_url=f"{ORIGIN}/", tabs=()),
        now_ms=1,
    )


async def test_persisted_storage_list_get_set_delete_clear(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        profile_id = await _ensure(app, "disk")
        _seed(
            app,
            profile_id,
            StorageState(
                cookies=(Cookie(name="sid", value="v", domain="app.test"),),
                origins=(
                    OriginStorage(ORIGIN, {"a": "1"}),
                    OriginStorage(OTHER, {"b": "2"}),
                ),
            ),
        )
        all_origins = await app.tools.dispatch(
            "page_storage", {"action": "storage_list", "profile_id": profile_id}
        )
        assert all_origins.data["count"] == 2
        one = await app.tools.dispatch(
            "page_storage", {"action": "storage_list", "profile_id": profile_id, "origin": ORIGIN}
        )
        assert one.data["items"] == {"a": "1"}
        no_origin = await app.tools.dispatch(
            "page_storage", {"action": "storage_get", "profile_id": profile_id, "key": "a"}
        )
        assert _error(no_origin) == ErrorCode.TOOL_ACTION_INVALID
        got = await app.tools.dispatch(
            "page_storage",
            {"action": "storage_get", "profile_id": profile_id, "origin": ORIGIN, "key": "a"},
        )
        assert got.data["value"] == "1"
        deleted = await app.tools.dispatch(
            "page_storage",
            {"action": "storage_delete", "profile_id": profile_id, "origin": ORIGIN, "key": "a"},
        )
        assert deleted.data["deleted"] is True
        missing = await app.tools.dispatch(
            "page_storage",
            {"action": "storage_delete", "profile_id": profile_id, "origin": ORIGIN, "key": "a"},
        )
        assert missing.data["deleted"] is False
        cleared = await app.tools.dispatch(
            "page_storage", {"action": "storage_clear", "profile_id": profile_id, "origin": OTHER}
        )
        assert cleared.data["cleared"] == 1
        bad_kind = await app.tools.dispatch(
            "page_storage",
            {"action": "storage_list", "profile_id": profile_id, "storage": "cookies"},
        )
        assert _error(bad_kind) == ErrorCode.TOOL_ACTION_INVALID
    finally:
        await app.close()


async def test_persisted_storage_without_state(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        profile_id = await _ensure(app, "empty")
        assert (
            await app.tools.dispatch(
                "page_storage", {"action": "storage_get", "profile_id": profile_id, "key": "k"}
            )
        ).data["found"] is False
        assert (
            await app.tools.dispatch(
                "page_storage", {"action": "storage_delete", "profile_id": profile_id, "key": "k"}
            )
        ).data["deleted"] is False
        assert (
            await app.tools.dispatch(
                "page_storage", {"action": "storage_clear", "profile_id": profile_id}
            )
        ).data["cleared"] == 0
        no_origin = await app.tools.dispatch(
            "page_storage",
            {"action": "storage_set", "profile_id": profile_id, "key": "k", "value": "v"},
        )
        assert _error(no_origin) == ErrorCode.TOOL_ACTION_INVALID
        prune = await app.tools.dispatch(
            "page_storage", {"action": "state_prune", "profile_id": profile_id}
        )
        assert _error(prune) == ErrorCode.CHECKPOINT_FAILED
    finally:
        await app.close()


async def test_persisted_cookies_import_delete_and_clear(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        profile_id = await _ensure(app, "cookies")
        imported = await app.tools.dispatch(
            "page_storage",
            {
                "action": "cookie_import",
                "profile_id": profile_id,
                "cookies": [
                    {"name": "a", "value": "1", "domain": "app.test"},
                    {"name": "b", "value": "2", "domain": "app.test"},
                ],
            },
        )
        assert imported.data["imported"] == 2
        deleted = await app.tools.dispatch(
            "page_storage",
            {
                "action": "cookie_delete",
                "profile_id": profile_id,
                "name": "a",
                "domain": "app.test",
                "path": "/",
            },
        )
        assert deleted.data["deleted"] == 1
        cleared = await app.tools.dispatch(
            "page_storage", {"action": "cookie_clear", "profile_id": profile_id}
        )
        assert cleared.data["deleted"] == 1
        empty = await app.tools.dispatch(
            "page_storage", {"action": "cookie_clear", "profile_id": await _ensure(app, "empty2")}
        )
        assert empty.data["deleted"] == 0
        bad = await app.tools.dispatch(
            "page_storage",
            {"action": "cookie_set", "profile_id": profile_id, "cookie": {"name": "x"}},
        )
        assert _error(bad) == ErrorCode.TOOL_ACTION_INVALID
    finally:
        await app.close()


async def test_live_storage_origin_mismatch_and_unknown_action(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        session_id = await _open(app)
        mismatch = await app.tools.dispatch(
            "page_storage", {"action": "storage_list", "session_id": session_id, "origin": OTHER}
        )
        assert _error(mismatch) == ErrorCode.POLICY_BLOCKED
        unknown = await app.tools.dispatch(
            "page_storage", {"action": "bogus", "session_id": session_id}
        )
        assert _error(unknown) == ErrorCode.TOOL_ACTION_INVALID
        both = await app.tools.dispatch(
            "page_profile", {"action": "get", "profile_id": "p1", "profile_name": "other"}
        )
        assert _error(both) == ErrorCode.PROFILE_CONFLICT
    finally:
        await app.close()


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "p1"})
    assert opened.ok is True, opened.error
    return str(opened.data["session"]["session_id"])


async def test_profile_list_offset_and_missing_keys(tmp_path: Path) -> None:
    app = await _app(tmp_path, key_backend="none")
    try:
        negative = await app.tools.dispatch("page_profile", {"action": "list", "offset": -1})
        assert _error(negative) == ErrorCode.TOOL_ACTION_INVALID
        profile_id = await _ensure(app, "nokeys")
        rotate = await app.tools.dispatch(
            "page_profile", {"action": "rotate_key", "profile_id": profile_id}
        )
        assert _error(rotate) == ErrorCode.KEY_BACKEND_UNAVAILABLE
    finally:
        await app.close()


async def test_idb_missing_db_store_and_cache_errors(tmp_path: Path) -> None:
    app = await _app(tmp_path, persistent=True)
    try:
        session_id = await _open(app)
        missing_db = await app.tools.dispatch(
            "page_storage", {"action": "idb_store_list", "session_id": session_id, "db": "absent"}
        )
        assert _error(missing_db) == ErrorCode.TOOL_ACTION_INVALID
        app.storage._ops.idb = {"db": {"s": {}}}  # noqa: SLF001 - fake seed
        missing_store = await app.tools.dispatch(
            "page_storage",
            {"action": "idb_keys", "session_id": session_id, "db": "db", "store": "absent"},
        )
        assert _error(missing_store) == ErrorCode.TOOL_ACTION_INVALID
        missing_cache = await app.tools.dispatch(
            "page_storage", {"action": "cache_delete", "session_id": session_id, "name": "absent"}
        )
        assert missing_cache.ok is True and missing_cache.data["deleted"] is False
        too_many = await app.tools.dispatch(
            "page_storage",
            {
                "action": "idb_keys",
                "session_id": session_id,
                "db": "db",
                "store": "s",
                "limit": 1001,
            },
        )
        assert _error(too_many) == ErrorCode.TOOL_ACTION_INVALID
    finally:
        await app.close()


async def test_clone_persistent_carrier_closed_copies_home(tmp_path: Path) -> None:
    app = await _app(tmp_path, persistent=True)
    try:
        profile_id = await _ensure(app, "persist")
        home = app.home.ensure(profile_id)
        Path(home, "state.bin").write_bytes(b"native")
        _seed(
            app,
            profile_id,
            StorageState(
                cookies=(),
                origins=(OriginStorage(ORIGIN, {"k": "v"}),),
                idb=CarrierState(Carrier.PERSISTENT, ("db",)),
            ),
        )
        clone = await app.tools.dispatch(
            "page_profile", {"action": "clone", "profile_id": profile_id, "name": "copy"}
        )
        assert clone.ok is True, clone.error
        target = clone.data["profile"]["profile_id"]
        assert app.home.exists(target) is True
        assert Path(app.home.ensure(target), "state.bin").read_bytes() == b"native"
    finally:
        await app.close()


async def test_clone_persistent_carrier_live_is_unsupported(tmp_path: Path) -> None:
    app = await _app(tmp_path, persistent=True)
    try:
        profile_id = await _ensure(app, "persist")
        _seed(
            app,
            profile_id,
            StorageState(
                cookies=(),
                origins=(OriginStorage(ORIGIN, {"k": "v"}),),
                idb=CarrierState(Carrier.PERSISTENT, ("db",)),
            ),
        )
        opened = await app.tools.dispatch(
            "page_session", {"action": "open", "profile_id": profile_id}
        )
        assert opened.ok is True
        session_id = opened.data["session"]["session_id"]
        await app.tools.dispatch("page_session", {"action": "checkpoint", "session_id": session_id})
        clone = await app.tools.dispatch(
            "page_profile", {"action": "clone", "profile_id": profile_id, "name": "copy"}
        )
        assert _error(clone) == ErrorCode.IDB_EXPORT_UNSUPPORTED
    finally:
        await app.close()


async def test_resolve_both_and_no_selector(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        profile_id = await _ensure(app, "both")
        ok = await app.tools.dispatch(
            "page_profile", {"action": "get", "profile_id": profile_id, "profile_name": "both"}
        )
        assert ok.ok is True, ok.error
        import pytest as _pytest

        with _pytest.raises(PageHandError) as exc:
            app.profiles.resolve_existing()
        assert exc.value.code is ErrorCode.TOOL_ACTION_INVALID
    finally:
        await app.close()


async def test_clone_ephemeral_carrier_is_unsupported(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        profile_id = await _ensure(app, "eph")
        _seed(
            app,
            profile_id,
            StorageState(
                cookies=(),
                origins=(OriginStorage(ORIGIN, {"k": "v"}),),
                idb=CarrierState(Carrier.PERSISTENT, ("db",)),
            ),
        )
        clone = await app.tools.dispatch(
            "page_profile", {"action": "clone", "profile_id": profile_id, "name": "copy"}
        )
        assert _error(clone) == ErrorCode.IDB_EXPORT_UNSUPPORTED
    finally:
        await app.close()


async def test_clone_failure_discards_the_new_profile(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        profile_id = await _ensure(app, "source")
        _seed(
            app, profile_id, StorageState(cookies=(Cookie(name="a", value="v", domain="app.test"),))
        )
        assert app.state is not None
        original = app.state.persist

        def explode(*_args: object, **_kwargs: object) -> object:
            raise PageHandError(ErrorCode.STATE_WRITE_FAILED, "boom")

        app.state.persist = explode  # type: ignore[method-assign]
        try:
            clone = await app.tools.dispatch(
                "page_profile", {"action": "clone", "profile_id": profile_id, "name": "willfail"}
            )
            assert _error(clone) == ErrorCode.STATE_WRITE_FAILED
        finally:
            app.state.persist = original  # type: ignore[method-assign]
        gone = await app.tools.dispatch(
            "page_profile", {"action": "get", "profile_name": "willfail"}
        )
        assert _error(gone) == ErrorCode.PROFILE_NOT_FOUND
    finally:
        await app.close()


async def test_persisted_cookie_list_export_and_export_guard(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        profile_id = await _ensure(app, "cookie-list")
        _seed(
            app,
            profile_id,
            StorageState(cookies=(Cookie(name="sid", value="v", domain="app.test"),)),
        )
        listed = await app.tools.dispatch(
            "page_storage", {"action": "cookie_list", "profile_id": profile_id}
        )
        assert listed.data["count"] == 1
        exported = await app.tools.dispatch(
            "page_storage", {"action": "cookie_export", "profile_id": profile_id}
        )
        assert exported.data["cookies"][0]["value"] == "v"
        session_id = await _open(app)
        guarded = await app.tools.dispatch(
            "page_storage", {"action": "state_export", "session_id": session_id}
        )
        assert _error(guarded) == ErrorCode.PROFILE_BUSY
    finally:
        await app.close()


async def test_profile_export_guard_and_archived_import(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        source_id = await _ensure(app, "source")
        _seed(
            app, source_id, StorageState(cookies=(Cookie(name="a", value="v", domain="app.test"),))
        )
        opened = await app.tools.dispatch(
            "page_session", {"action": "open", "profile_id": source_id}
        )
        assert opened.ok is True, opened.error
        session_id = opened.data["session"]["session_id"]
        seeded = await app.tools.dispatch(
            "page_profile", {"action": "export", "profile_id": source_id}
        )
        assert seeded.ok is True, seeded.error
        fresh_id = await _ensure(app, "fresh")
        fresh = await app.tools.dispatch("page_session", {"action": "open", "profile_id": fresh_id})
        assert fresh.ok is True, fresh.error
        guarded = await app.tools.dispatch(
            "page_profile", {"action": "export", "profile_id": fresh_id}
        )
        assert _error(guarded) == ErrorCode.PROFILE_BUSY
        await app.tools.dispatch("page_session", {"action": "checkpoint", "session_id": session_id})
        exported = await app.tools.dispatch(
            "page_profile", {"action": "export", "profile_id": source_id}
        )
        assert exported.ok is True, exported.error
        ref = Path(str(exported.data["bundle"])).name
        target_id = await _ensure(app, "archived")
        await app.tools.dispatch("page_profile", {"action": "archive", "profile_id": target_id})
        blocked = await app.tools.dispatch(
            "page_profile", {"action": "import", "bundle": ref, "name": "archived"}
        )
        assert _error(blocked) == ErrorCode.PROFILE_ARCHIVED
    finally:
        await app.close()
