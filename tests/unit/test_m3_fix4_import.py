"""M3-FIX4 — imports honour the live guard and the one seq allocator (T-402)."""

from __future__ import annotations

from pathlib import Path

from pagehand.composition import App, build_app
from pagehand.config import Autonomy, Config, Toolset
from pagehand.domain.checkpoint import Checkpoint
from pagehand.domain.errors import ErrorCode
from pagehand.domain.state import Cookie, StorageState
from pagehand.interfaces.mcp.contract import ToolResult
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.secrets import FakePassphrase, FakeSecretSource
from tests.fakes.storage import FakeStorageOps


def _config(tmp_path: Path) -> Config:
    return Config(
        real_io=False,
        durable_profiles=True,
        db_path=tmp_path / "pagehand.db",
        state_bundle_root=tmp_path / "bundles",
        persistent_root=tmp_path / "profiles",
        autonomy=Autonomy.ASSISTED,
        toolset=Toolset.STATE,
    )


async def _app(tmp_path: Path) -> App:
    clock = FakeClock()
    return await build_app(
        _config(tmp_path),
        driver=FakeBrowserDriver(FakePage(url="https://app.test/")),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
        passphrase=FakePassphrase(),
        secret_source=FakeSecretSource(),
    )


def _code(result: ToolResult) -> ErrorCode:
    assert result.ok is False
    assert result.error is not None
    return ErrorCode(str(result.error["code"]))


async def _ensure(app: App, name: str) -> str:
    result = await app.tools.dispatch("page_profile", {"action": "ensure", "name": name})
    assert result.ok is True, result.error
    assert result.data is not None
    return str(result.data["profile"]["profile_id"])


def _seed(app: App, profile_id: str, *, seq: int = 1) -> None:
    assert app.state is not None
    app.state.persist(
        profile_id,
        StorageState(cookies=(Cookie(name="sid", value="bundle-cookie", domain="app.test"),)),
        Checkpoint(seq=seq, at_ms=1, last_url="https://app.test/", tabs=()),
        now_ms=1,
    )


async def _open(app: App, profile_id: str) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": profile_id})
    assert opened.ok is True, opened.error
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def _checkpoint(app: App, session_id: str) -> int:
    result = await app.tools.dispatch(
        "page_session", {"action": "checkpoint", "session_id": session_id}
    )
    assert result.ok is True, result.error
    assert result.data is not None
    return int(result.data["checkpoint_seq"])


async def _state_bundle(app: App, profile_id: str) -> str:
    exported = await app.tools.dispatch(
        "page_storage", {"action": "state_export", "profile_id": profile_id}
    )
    assert exported.ok is True, exported.error
    assert exported.data is not None
    return Path(str(exported.data["bundle"])).name


async def _profile_bundle(app: App, profile_id: str) -> str:
    exported = await app.tools.dispatch(
        "page_profile", {"action": "export", "profile_id": profile_id, "include": ["cookies"]}
    )
    assert exported.ok is True, exported.error
    assert exported.data is not None
    return Path(str(exported.data["bundle"])).name


async def test_state_import_refuses_a_live_profile_without_allow_persisted(
    tmp_path: Path,
) -> None:
    app = await _app(tmp_path)
    try:
        profile_id = await _ensure(app, "src")
        _seed(app, profile_id)
        ref = await _state_bundle(app, profile_id)
        session_id = await _open(app, profile_id)
        assert await _checkpoint(app, session_id) == 2

        refused = await app.tools.dispatch(
            "page_storage",
            {"action": "state_import", "bundle": ref, "name": "src"},
        )
        assert _code(refused) is ErrorCode.PROFILE_BUSY
        assert refused.error is not None
        assert refused.error["details"]["recoverable"] is True
        assert refused.error["details"]["session_id"] == session_id
        loaded = app.state.load_checkpoint(profile_id, now_ms=app.clock.now_ms())
        assert loaded is not None and loaded.checkpoint.seq == 2
    finally:
        await app.close()


async def test_profile_import_refuses_a_live_profile_then_allows_it(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        profile_id = await _ensure(app, "src")
        _seed(app, profile_id)
        ref = await _profile_bundle(app, profile_id)
        session_id = await _open(app, profile_id)
        await _checkpoint(app, session_id)

        refused = await app.tools.dispatch(
            "page_profile", {"action": "import", "bundle": ref, "name": "src"}
        )
        assert _code(refused) is ErrorCode.PROFILE_BUSY

        allowed = await app.tools.dispatch(
            "page_profile",
            {"action": "import", "bundle": ref, "name": "src", "allow_persisted": True},
        )
        assert allowed.ok is True, allowed.error
        assert allowed.data is not None
        assert int(allowed.data["checkpoint_seq"]) > 2
    finally:
        await app.close()


async def test_import_uses_the_one_seq_allocator(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        profile_id = await _ensure(app, "src")
        _seed(app, profile_id)
        ref = await _state_bundle(app, profile_id)
        session_id = await _open(app, profile_id)
        assert await _checkpoint(app, session_id) == 2
        # A live sequence ahead of the stored one: the old `stored + 1` formula
        # would write 3 and the next checkpoint would regress to 4 (T-402).
        app.sessions.peek(session_id).checkpoint_seq = 10

        imported = await app.tools.dispatch(
            "page_storage",
            {
                "action": "state_import",
                "bundle": ref,
                "name": "src",
                "allow_persisted": True,
            },
        )
        assert imported.ok is True, imported.error
        assert imported.data is not None
        assert int(imported.data["checkpoint_seq"]) == 11

        closed = await app.tools.dispatch(
            "page_session", {"action": "close", "session_id": session_id}
        )
        assert closed.ok is True, closed.error
        loaded = app.state.load_checkpoint(profile_id, now_ms=app.clock.now_ms())
        assert loaded is not None
        assert loaded.checkpoint.seq == 12
    finally:
        await app.close()
