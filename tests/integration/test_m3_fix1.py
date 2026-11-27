"""M3-FIX1 — runtime aspects, checkpoint seeding, auth epoch and delete purge."""

from __future__ import annotations

from pathlib import Path

import pytest

from pagehand.composition import App, build_app
from pagehand.config import Config, Toolset
from pagehand.domain.checkpoint import SessionPhase
from pagehand.domain.errors import ErrorCode
from pagehand.interfaces.mcp.contract import ToolResult
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend

ORIGIN = "https://app.test"


def _cookie(value: str) -> dict[str, object]:
    return {
        "name": "sid",
        "value": value,
        "domain": "app.test",
        "path": "/",
        "expires": -1,
        "httpOnly": False,
        "secure": False,
        "sameSite": "Lax",
    }


async def _app(
    tmp_path: Path, *, idle_timeout_ms: int = 30 * 60 * 1_000
) -> tuple[App, FakeClock, FakePage]:
    clock = FakeClock()
    page = FakePage(url=f"{ORIGIN}/home")
    config = Config(
        toolset=Toolset.STATE,
        real_io=False,
        durable_profiles=True,
        db_path=tmp_path / "pagehand.db",
        persistent_root=tmp_path / "profiles",
        state_bundle_root=tmp_path / "bundles",
        secret_root=tmp_path / "secrets",
        idle_timeout_ms=idle_timeout_ms,
    )
    app = await build_app(
        config,
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
    )
    return app, clock, page


async def _open(app: App, *, profile_id: str = "p1", owner_id: str = "agent") -> str:
    opened = await app.tools.dispatch(
        "page_session",
        {"action": "open", "profile_id": profile_id, "owner_id": owner_id},
    )
    assert opened.ok is True, opened.error
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


def _error(result: ToolResult) -> str:
    assert result.ok is False
    assert result.error is not None
    return str(result.error["code"])


async def test_mutating_dispatch_holds_the_write_lease_and_notes_action(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _clock, _page = await _app(tmp_path)
    try:
        session_id = await _open(app)
        session = app.sessions.get(session_id)
        original = app.actions.act
        seen: list[int] = []
        consistency: list[bool] = []
        ticks: list[int] = []

        async def wrapped(*args: object, **kwargs: object) -> dict[str, object]:
            seen.append(app.leases.in_flight(session_id))
            checkpoint = await app.tools._runtime.checkpoint_now(  # noqa: SLF001
                session, forced=True
            )
            if checkpoint is not None:
                consistency.append(checkpoint.consistent)
            return await original(*args, **kwargs)

        original_tick = app.checkpoints.tick

        async def counted_tick(*args: object, **kwargs: object) -> object:
            ticks.append(1)
            return await original_tick(*args, **kwargs)

        monkeypatch.setattr(app.actions, "act", wrapped)  # type: ignore[attr-defined]
        monkeypatch.setattr(app.checkpoints, "tick", counted_tick)  # type: ignore[attr-defined]
        acted = await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "press", "key": "Tab"}]},
        )
        assert acted.ok is True, acted.error
        assert seen == [1]
        assert consistency == [False], "a mid-action checkpoint must be inconsistent"
        assert ticks, "runtime must call CheckpointService.tick"
        assert app.leases.in_flight(session_id) == 0
        assert app.leases.write_owner(session_id) == "agent"
        assert session.actions_since_checkpoint >= 1
    finally:
        await app.close()


async def test_two_attached_owners_raise_session_leased(tmp_path: Path) -> None:
    app, _clock, _page = await _app(tmp_path)
    try:
        await _open(app)
        second = await app.tools.dispatch(
            "page_session",
            {
                "action": "open",
                "profile_id": "p1",
                "owner_id": "intruder",
                "attach": True,
            },
        )
        assert _error(second) == ErrorCode.SESSION_LEASED
    finally:
        await app.close()


async def test_idle_sweep_suspends_and_checkpoints(tmp_path: Path) -> None:
    app, clock, _page = await _app(tmp_path, idle_timeout_ms=1_000)
    try:
        session_id = await _open(app)
        clock.advance(1_500)
        swept = await app.sweep()
        assert session_id in swept["suspended"]
        session = app.sessions.peek(session_id)
        assert session.phase() is SessionPhase.SUSPENDED
        assert session.checkpoint_seq >= 1
    finally:
        await app.close()


async def test_reopen_seeds_sequence_and_never_wipes_cookies(tmp_path: Path) -> None:
    app, _clock, _page = await _app(tmp_path)
    try:
        session_id = await _open(app, profile_id="seed")
        stored = await app.tools.dispatch(
            "page_storage",
            {"action": "cookie_set", "session_id": session_id, "cookie": _cookie("persisted")},
        )
        assert stored.ok is True, stored.error
        closed = await app.tools.dispatch(
            "page_session", {"action": "close", "session_id": session_id}
        )
        assert closed.ok is True, closed.error
        reopened = await _open(app, profile_id="seed")
        session = app.sessions.get(reopened)
        assert session.checkpoint_seq >= 1
        checkpoint = await app.tools.dispatch(
            "page_session", {"action": "checkpoint", "session_id": reopened}
        )
        assert checkpoint.ok is True, checkpoint.error
        assert checkpoint.data["checkpoint_seq"] >= 2
        loaded = app.state.load_checkpoint("seed", now_ms=app.clock.now_ms())
        assert loaded is not None
        assert any(cookie.value == "persisted" for cookie in loaded.state.cookies)
    finally:
        await app.close()


async def test_persist_after_rotation_recovers_without_auth_stale(tmp_path: Path) -> None:
    app, _clock, _page = await _app(tmp_path)
    try:
        ensured = await app.tools.dispatch("page_profile", {"action": "ensure", "name": "rotate"})
        assert ensured.ok is True, ensured.error
        assert ensured.data is not None
        profile_id = str(ensured.data["profile"]["profile_id"])
        rotated = await app.tools.dispatch(
            "page_profile", {"action": "rotate_auth", "profile_id": profile_id}
        )
        assert rotated.ok is True, rotated.error
        stored = await app.tools.dispatch(
            "page_storage",
            {"action": "cookie_set", "profile_id": profile_id, "cookie": _cookie("post-rotate")},
        )
        assert stored.ok is True, stored.error
        recovered = await app.tools.dispatch(
            "page_session", {"action": "recover", "profile_id": profile_id}
        )
        assert recovered.ok is True, recovered.error
        assert recovered.data["recovered"] is True
    finally:
        await app.close()


async def test_delete_purges_state_keys_and_blocks_reads(tmp_path: Path) -> None:
    app, _clock, _page = await _app(tmp_path)
    try:
        created = await app.tools.dispatch("page_profile", {"action": "ensure", "name": "gone"})
        assert created.ok is True, created.error
        profile_id = str(created.data["profile"]["profile_id"])
        stored = await app.tools.dispatch(
            "page_storage",
            {"action": "cookie_set", "profile_id": profile_id, "cookie": _cookie("v")},
        )
        assert stored.ok is True, stored.error
        home = app.home.ensure(profile_id)
        deleted = await app.tools.dispatch(
            "page_profile", {"action": "delete", "profile_id": profile_id, "force": True}
        )
        assert deleted.ok is True, deleted.error
        assert app.profiles.get(profile_id).lifecycle.value == "deleted"
        assert app.profiles._store.load_key(profile_id) is None  # noqa: SLF001
        assert app.state.load_checkpoint(profile_id, now_ms=app.clock.now_ms()) is None
        assert not Path(home).exists()
        published = await app.tools.dispatch(
            "page_profile", {"action": "export", "profile_id": profile_id}
        )
        assert _error(published) == ErrorCode.PROFILE_ARCHIVED
        cookies = await app.tools.dispatch(
            "page_storage", {"action": "cookie_list", "profile_id": profile_id}
        )
        assert _error(cookies) == ErrorCode.PROFILE_ARCHIVED
        connection = app.profiles._store.connection  # noqa: SLF001
        for table in ("profile_state", "profile_keys"):
            count = connection.execute(
                f"SELECT COUNT(*) AS n FROM {table} WHERE profile_id=?", (profile_id,)
            ).fetchone()["n"]
            assert int(count) == 0
    finally:
        await app.close()


async def test_storage_read_branches_and_cookie_export(tmp_path: Path) -> None:
    import pagehand.application.storage_support as support
    from pagehand.application.storage_support import StorageTarget, validate_cookie
    from pagehand.domain.errors import PageHandError

    app, _clock, _page = await _app(tmp_path)
    try:
        ensured = await app.tools.dispatch("page_profile", {"action": "ensure", "name": "p1"})
        assert ensured.data is not None
        profile_id = ensured.data["profile"]["profile_id"]
        target = StorageTarget(profile_id=str(profile_id), session=None)
        assert target.live is False
        for action in ("storage_get", "storage_set", "storage_delete", "storage_clear"):
            result = await app.tools.dispatch(
                "page_storage",
                {
                    "action": action,
                    "profile_id": profile_id,
                    "storage": "session",
                    "key": "k",
                    "value": "v",
                },
            )
            assert _error(result) == ErrorCode.TOOL_ACTION_INVALID
        session_id = await _open(app, profile_id="live-keys")
        _page.session_storage = {"k": "v"}
        live_get = await app.tools.dispatch(
            "page_storage",
            {
                "action": "storage_get",
                "session_id": session_id,
                "storage": "session",
                "key": "k",
            },
        )
        assert live_get.ok is True and live_get.data["value"] == "v"
        live_missing = await app.tools.dispatch(
            "page_storage",
            {
                "action": "storage_get",
                "session_id": session_id,
                "storage": "session",
                "key": "absent",
            },
        )
        assert live_missing.ok is True and live_missing.data["value"] is None
        missing = await app.tools.dispatch(
            "page_storage",
            {"action": "storage_get", "profile_id": profile_id, "key": "k"},
        )
        assert missing.ok is True and missing.data["found"] is False
        exported = await app.tools.dispatch(
            "page_storage", {"action": "cookie_export", "profile_id": profile_id}
        )
        assert exported.ok is True
        direct = await app.storage.cookie_export(target)
        assert direct["count"] == 0
        original = support.cookie_from_payload

        def explode(_raw: object) -> object:
            raise PageHandError(ErrorCode.POLICY_BLOCKED, "other")

        support.cookie_from_payload = explode
        try:
            with pytest.raises(PageHandError) as other:
                validate_cookie({"name": "a"})
            assert other.value.code is ErrorCode.POLICY_BLOCKED
        finally:
            support.cookie_from_payload = original
    finally:
        await app.close()


async def test_state_prune_without_a_state_backend_is_named(tmp_path: Path) -> None:
    clock = FakeClock()
    app = await build_app(
        Config(real_io=False, toolset=Toolset.STATE),
        driver=FakeBrowserDriver(FakePage(url=f"{ORIGIN}/home")),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        ensured = await app.tools.dispatch("page_profile", {"action": "ensure", "name": "p1"})
        assert ensured.data is not None
        watched = ensured.data["profile"]["profile_id"]
        pruned = await app.tools.dispatch(
            "page_storage",
            {"action": "state_prune", "profile_id": watched, "origins": [], "carriers": []},
        )
        assert _error(pruned) == ErrorCode.CONFIG_INVALID
    finally:
        await app.close()


async def test_open_after_rotation_keeps_seq_without_installing_stale_state(
    tmp_path: Path,
) -> None:
    app, _clock, _page = await _app(tmp_path)
    try:
        session_id = await _open(app, profile_id="stale")
        checkpoint = await app.tools.dispatch(
            "page_session", {"action": "checkpoint", "session_id": session_id}
        )
        assert checkpoint.ok is True
        await app.tools.dispatch("page_session", {"action": "close", "session_id": session_id})
        await app.tools.dispatch("page_profile", {"action": "rotate_auth", "profile_id": "stale"})
        reopened = await _open(app, profile_id="stale")
        session = app.sessions.get(reopened)
        assert session.checkpoint_seq >= 1
        assert session.hydrated is False
    finally:
        await app.close()


async def test_profile_status_reports_suspended_and_expired_sessions(tmp_path: Path) -> None:
    app, _clock, _page = await _app(tmp_path)
    try:
        session_id = await _open(app, profile_id="status-profile")
        await app.sessions.suspend(session_id)
        listed = await app.tools.dispatch("page_profile", {"action": "list"})
        assert listed.ok is True and listed.data is not None
        row = next(item for item in listed.data["profiles"] if item["name"] == "status-profile")
        assert row["status"] == "suspended"
        assert row["session_state"] == "suspended"

        app.sessions.expire(session_id)
        expired = await app.tools.dispatch(
            "page_session",
            {
                "action": "open",
                "profile_id": "status-profile",
                "attach": True,
            },
        )
        assert _error(expired) == ErrorCode.SESSION_EXPIRED
    finally:
        await app.close()
