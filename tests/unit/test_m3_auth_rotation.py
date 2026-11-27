"""M3-S4 — auth epoch rotation (T-390): stale snapshot vs revoked reuse."""

from __future__ import annotations

from pathlib import Path

from pagehand.composition import App, build_app
from pagehand.config import Autonomy, Config, Toolset
from pagehand.domain.errors import ErrorCode
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.storage import FakeStorageOps


async def _app(tmp_path: Path) -> App:
    clock = FakeClock()
    return await build_app(
        Config(
            real_io=False,
            durable_profiles=True,
            db_path=tmp_path / "pagehand.db",
            autonomy=Autonomy.ASSISTED,
            toolset=Toolset.STATE,
        ),
        driver=FakeBrowserDriver(FakePage(url="https://app.test/")),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
    )


def _code(result: object) -> ErrorCode:
    error = getattr(result, "error", None)
    assert isinstance(error, dict)
    return ErrorCode(str(error["code"]))


async def _open(app: App, name: str) -> tuple[str, str]:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_name": name})
    assert opened.data is not None
    session = opened.data["session"]
    return str(session["session_id"]), str(session["profile_id"])


async def _checkpoint(app: App, session_id: str) -> int:
    checkpoint = await app.tools.dispatch(
        "page_session", {"action": "checkpoint", "session_id": session_id}
    )
    assert checkpoint.ok is True, checkpoint.error
    assert checkpoint.data is not None
    return int(checkpoint.data["checkpoint_seq"])


async def test_t390_pre_rotation_checkpoint_is_auth_stale_then_conflict(
    tmp_path: Path,
) -> None:
    app = await _app(tmp_path)
    try:
        session_id, profile_id = await _open(app, "work")
        assert await _checkpoint(app, session_id) == 1
        await app.tools.dispatch("page_session", {"action": "close", "session_id": session_id})
        rotated = await app.tools.dispatch(
            "page_profile", {"action": "rotate_auth", "profile_name": "work"}
        )
        assert rotated.ok is True, rotated.error
        assert rotated.data is not None
        assert rotated.data["auth_epoch"] == 1
        stale = await app.tools.dispatch(
            "page_session", {"action": "recover", "profile_id": profile_id}
        )
        assert _code(stale) is ErrorCode.AUTH_STALE
        reuse = await app.tools.dispatch(
            "page_session", {"action": "recover", "profile_id": profile_id}
        )
        assert _code(reuse) is ErrorCode.AUTH_CONFLICT
    finally:
        await app.close()


async def test_t390_clone_pre_rotation_is_stale_and_rotated_clone_conflicts(
    tmp_path: Path,
) -> None:
    app = await _app(tmp_path)
    try:
        session_id, source_id = await _open(app, "source")
        await _checkpoint(app, session_id)
        await app.tools.dispatch("page_session", {"action": "close", "session_id": session_id})
        await app.tools.dispatch(
            "page_profile", {"action": "rotate_auth", "profile_name": "source"}
        )
        stale = await app.tools.dispatch(
            "page_profile", {"action": "clone", "profile_id": source_id, "name": "copy"}
        )
        assert _code(stale) is ErrorCode.AUTH_STALE

        other_session, other_id = await _open(app, "rotating")
        await app.tools.dispatch("page_session", {"action": "close", "session_id": other_session})
        await app.tools.dispatch(
            "page_profile", {"action": "rotate_auth", "profile_name": "rotating"}
        )
        other_session, _other_id = await _open(app, "rotating")
        await _checkpoint(app, other_session)
        conflict = await app.tools.dispatch(
            "page_profile", {"action": "clone", "profile_id": other_id, "name": "copy2"}
        )
        assert _code(conflict) is ErrorCode.AUTH_CONFLICT
    finally:
        await app.close()


async def test_t390_rotated_checkpoint_carries_the_new_epoch(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        ensured = await app.tools.dispatch("page_profile", {"action": "ensure", "name": "epoch"})
        assert ensured.ok is True, ensured.error
        await app.tools.dispatch("page_profile", {"action": "rotate_auth", "profile_name": "epoch"})
        session_id, profile_id = await _open(app, "epoch")
        await _checkpoint(app, session_id)
        loaded = app.checkpoints.recover(profile_id, now_ms=app.clock.now_ms())
        assert loaded is not None
        assert loaded.checkpoint.auth_epoch == 1
    finally:
        await app.close()


async def test_t390_rotate_auth_is_refused_on_archived_profile(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        await _open(app, "arch")
        closed = await app.tools.dispatch("page_session", {"action": "list"})
        assert closed.data is not None
        session_id = str(closed.data["sessions"][0]["session_id"])
        await app.tools.dispatch("page_session", {"action": "close", "session_id": session_id})
        archived = await app.tools.dispatch(
            "page_profile", {"action": "archive", "profile_name": "arch"}
        )
        assert archived.ok is True
        refused = await app.tools.dispatch(
            "page_profile", {"action": "rotate_auth", "profile_name": "arch"}
        )
        assert _code(refused) is ErrorCode.PROFILE_ARCHIVED
    finally:
        await app.close()


async def test_rotate_auth_is_refused_while_a_session_is_live(tmp_path: Path) -> None:
    """A live context still holds revoked cookies; rotating would re-stamp it."""
    app = await _app(tmp_path)
    try:
        session_id, profile_id = await _open(app, "busy")
        refused = await app.tools.dispatch(
            "page_profile", {"action": "rotate_auth", "profile_name": "busy"}
        )
        assert _code(refused) is ErrorCode.PROFILE_BUSY
        assert refused.error is not None
        assert refused.error["details"]["session_id"] == session_id
        assert refused.error["details"]["recoverable"] is True
        assert app.profiles.get(profile_id).auth_epoch == 0
    finally:
        await app.close()


async def test_rotation_across_restart_never_reinstates_a_revoked_cookie(
    tmp_path: Path,
) -> None:
    """Checkpoint(epoch 0) → close → rotate → reopen must not restore old auth."""
    clock = FakeClock()
    page = FakePage(
        url="https://app.test/",
        cookies_state=[
            {
                "name": "sid",
                "value": "revoked-token",
                "domain": "app.test",
                "path": "/",
                "expires": -1,
                "httpOnly": True,
                "secure": True,
                "sameSite": "Lax",
            }
        ],
    )
    config = Config(
        real_io=False,
        durable_profiles=True,
        db_path=tmp_path / "pagehand.db",
        autonomy=Autonomy.ASSISTED,
        toolset=Toolset.STATE,
    )
    first = await build_app(
        config,
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
    )
    profile_id = ""
    try:
        session_id, profile_id = await _open(first, "restart")
        assert await _checkpoint(first, session_id) == 1
        await first.tools.dispatch("page_session", {"action": "close", "session_id": session_id})
        rotated = await first.tools.dispatch(
            "page_profile", {"action": "rotate_auth", "profile_name": "restart"}
        )
        assert rotated.ok is True, rotated.error
        assert rotated.data is not None and rotated.data["auth_epoch"] == 1
    finally:
        await first.close()

    second_page = FakePage(url="https://app.test/")
    second = await build_app(
        config,
        driver=FakeBrowserDriver(second_page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
    )
    try:
        reopened = await second.tools.dispatch(
            "page_session", {"action": "open", "profile_name": "restart"}
        )
        assert reopened.ok is True, reopened.error
        assert reopened.data is not None
        assert second.profiles.get(profile_id).auth_epoch == 1
        restored = {str(cookie.get("value")) for cookie in second_page.cookies_state}
        assert "revoked-token" not in restored
        session = second.sessions.peek(str(reopened.data["session"]["session_id"]))
        assert session.hydrated is False
    finally:
        await second.close()
