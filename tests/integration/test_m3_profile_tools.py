"""M3-S3 integration — page_profile clone/import/archive through the tool boundary."""

from __future__ import annotations

from pathlib import Path

from pagehand.composition import App, build_app
from pagehand.config import Config, Toolset
from pagehand.domain.checkpoint import Checkpoint
from pagehand.domain.errors import ErrorCode
from pagehand.domain.state import Cookie, OriginStorage, StorageState
from pagehand.interfaces.mcp.contract import ToolResult
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.secrets import FakePassphrase, FakeSecretSource
from tests.fakes.storage import FakeStorageOps


def _config(tmp_path: Path) -> Config:
    return Config(
        toolset=Toolset.STATE,
        real_io=False,
        durable_profiles=True,
        db_path=tmp_path / "pagehand.db",
        persistent_root=tmp_path / "profiles",
        state_bundle_root=tmp_path / "bundles",
        secret_root=tmp_path / "secrets",
    )


async def _app(tmp_path: Path) -> tuple[App, FakeClock, FakePage]:
    clock = FakeClock()
    page = FakePage(url="https://app.test/")
    app = await build_app(
        _config(tmp_path),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
        passphrase=FakePassphrase(),
        secret_source=FakeSecretSource(),
    )
    return app, clock, page


def _error(result: ToolResult) -> str:
    assert result.ok is False
    error = result.error
    assert error is not None
    return str(error["code"])


async def _ensure(app: App, name: str) -> str:
    result = await app.tools.dispatch("page_profile", {"action": "ensure", "name": name})
    assert result.ok is True, result.error
    return str(result.data["profile"]["profile_id"])


async def test_t123_clone_copies_state_into_an_independent_profile(tmp_path: Path) -> None:
    app, _clock, _page = await _app(tmp_path)
    try:
        source_id = await _ensure(app, "source")
        assert app.state is not None
        app.state.persist(
            source_id,
            StorageState(
                cookies=(Cookie(name="sid", value="source-cookie", domain="app.test"),),
                origins=(OriginStorage("https://app.test", {"token": "source-local"}),),
            ),
            Checkpoint(seq=1, at_ms=1, last_url="https://app.test/", tabs=("https://app.test/",)),
            now_ms=1,
        )
        cloned = await app.tools.dispatch(
            "page_profile", {"action": "clone", "profile_id": source_id, "name": "copy"}
        )
        assert cloned.ok is True, cloned.error
        copy_id = cloned.data["profile"]["profile_id"]
        assert copy_id != source_id
        source = app.state.load_checkpoint(source_id, now_ms=app.clock.now_ms())
        copy = app.state.load_checkpoint(copy_id, now_ms=app.clock.now_ms())
        assert source is not None and copy is not None
        assert copy.state.cookies[0].value == "source-cookie"
        assert copy.state.origins[0].local["token"] == "source-local"
        assert source.state.cookies[0].value == "source-cookie"
        source_key = app.profiles._store.load_key(source_id)  # noqa: SLF001
        copy_key = app.profiles._store.load_key(copy_id)  # noqa: SLF001
        assert source_key is not None and copy_key is not None
        assert source_key.wrapped != copy_key.wrapped
    finally:
        await app.close()


async def test_clone_conflict_and_live_checkpoint_gate(tmp_path: Path) -> None:
    app, _clock, _page = await _app(tmp_path)
    try:
        source_id = await _ensure(app, "source")
        duplicate = await app.tools.dispatch(
            "page_profile", {"action": "clone", "profile_id": source_id, "name": "source"}
        )
        assert _error(duplicate) == ErrorCode.PROFILE_CONFLICT

        opened = await app.tools.dispatch(
            "page_session", {"action": "open", "profile_id": source_id}
        )
        assert opened.ok is True
        session_id = opened.data["session"]["session_id"]
        before = await app.tools.dispatch(
            "page_profile", {"action": "clone", "profile_id": source_id, "name": "late"}
        )
        assert _error(before) == ErrorCode.PROFILE_BUSY
        assert before.error["details"]["reason"] == "checkpoint_required"

        checkpoint = await app.tools.dispatch(
            "page_session", {"action": "checkpoint", "session_id": session_id}
        )
        assert checkpoint.ok is True, checkpoint.error
        after = await app.tools.dispatch(
            "page_profile", {"action": "clone", "profile_id": source_id, "name": "late"}
        )
        assert after.ok is True, after.error
    finally:
        await app.close()


async def test_archived_profile_is_not_cloneable(tmp_path: Path) -> None:
    app, _clock, _page = await _app(tmp_path)
    try:
        source_id = await _ensure(app, "source")
        await app.tools.dispatch("page_profile", {"action": "archive", "profile_id": source_id})
        result = await app.tools.dispatch(
            "page_profile", {"action": "clone", "profile_id": source_id, "name": "copy"}
        )
        assert _error(result) == ErrorCode.PROFILE_ARCHIVED
    finally:
        await app.close()


async def test_profile_import_rejects_a_state_bundle(tmp_path: Path) -> None:
    app, _clock, _page = await _app(tmp_path)
    try:
        source_id = await _ensure(app, "source")
        assert app.state is not None
        app.state.persist(
            source_id,
            StorageState(cookies=(Cookie(name="sid", value="v", domain="app.test"),)),
            Checkpoint(seq=1, at_ms=1, last_url="https://app.test/", tabs=()),
            now_ms=1,
        )
        exported = await app.tools.dispatch(
            "page_storage",
            {"action": "state_export", "profile_id": source_id},
        )
        assert exported.ok is True, exported.error
        ref = Path(str(exported.data["bundle"])).name
        wrong_kind = await app.tools.dispatch(
            "page_profile",
            {"action": "import", "bundle": ref},
        )
        assert _error(wrong_kind) == ErrorCode.STATE_CORRUPT
    finally:
        await app.close()
