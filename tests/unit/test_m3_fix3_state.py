"""M3-FIX3 — one checkpoint seq allocator, busy expiry, strict args, otp masking."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pagehand.composition import App, build_app
from pagehand.config import Config, Toolset, load_config
from pagehand.domain.bounds import Bounds
from pagehand.domain.config_guard import dangerous_flags
from pagehand.domain.errors import ErrorCode, PageHandError
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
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


def _page(rows: list[dict[str, str]] | None = None) -> FakePage:
    return FakePage(url=f"{ORIGIN}/home", rows_data=rows, cookies_state=[_cookie("sid", "live")])


async def _app(
    tmp_path: Path,
    page: FakePage,
    *,
    bounds: Bounds | None = None,
) -> tuple[App, FakeClock]:
    clock = FakeClock()
    app = await build_app(
        Config(
            real_io=False,
            durable_profiles=True,
            toolset=Toolset.STATE,
            db_path=tmp_path / "pagehand.db",
            artifact_root=tmp_path / "artifacts",
            bounds=bounds or Bounds(),
        ),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
    )
    return app, clock


async def _open(app: App, profile: str = "p1") -> str:
    result = await app.tools.dispatch("page_session", {"action": "open", "profile_id": profile})
    assert result.ok is True, result.error
    assert result.data is not None
    return str(result.data["session"]["session_id"])


async def _checkpoint(app: App, session_id: str) -> int:
    result = await app.tools.dispatch(
        "page_session", {"action": "checkpoint", "session_id": session_id}
    )
    assert result.ok is True, result.error
    assert result.data is not None
    return int(result.data["checkpoint_seq"])


def _code(result: object) -> ErrorCode:
    error = getattr(result, "error", None)
    assert isinstance(error, dict)
    return ErrorCode(str(error["code"]))


async def test_profile_scoped_write_is_refused_while_live_unless_allowed(
    tmp_path: Path,
) -> None:
    page = _page()
    app, _clock = await _app(tmp_path, page)
    try:
        session_id = await _open(app)
        assert await _checkpoint(app, session_id) == 1
        refused = await app.tools.dispatch(
            "page_storage",
            {"action": "cookie_set", "profile_id": "p1", "cookie": _cookie("extra", "x")},
        )
        assert _code(refused) is ErrorCode.PROFILE_BUSY
        assert refused.error is not None
        assert refused.error["details"]["recoverable"] is True

        allowed = await app.tools.dispatch(
            "page_storage",
            {
                "action": "cookie_set",
                "profile_id": "p1",
                "cookie": _cookie("extra", "x"),
                "allow_persisted": True,
            },
        )
        assert allowed.ok is True, allowed.error
        assert allowed.data is not None
        assert int(allowed.data["checkpoint_seq"]) > 1

        await app.tools.dispatch("page_session", {"action": "close", "session_id": session_id})
        reopened = await _open(app)
        await _checkpoint(app, reopened)
        loaded = app.state.load_checkpoint("p1", now_ms=app.clock.now_ms())
        assert loaded is not None
        assert "extra" in {cookie.name for cookie in loaded.state.cookies}
    finally:
        await app.close()


async def test_one_seq_allocator_is_monotonic_and_never_loses_a_cookie(
    tmp_path: Path,
) -> None:
    page = _page()
    app, _clock = await _app(tmp_path, page)
    try:
        session_id = await _open(app)
        assert await _checkpoint(app, session_id) == 1
        live_write = await app.tools.dispatch(
            "page_storage",
            {"action": "cookie_set", "session_id": session_id, "cookie": _cookie("live", "a")},
        )
        assert live_write.ok is True, live_write.error
        await page.add_cookies([_cookie("live", "a")])
        await app.tools.dispatch("page_session", {"action": "close", "session_id": session_id})

        persisted = await app.tools.dispatch(
            "page_storage",
            {"action": "cookie_set", "profile_id": "p1", "cookie": _cookie("disk", "b")},
        )
        assert persisted.ok is True, persisted.error
        assert persisted.data is not None
        assert persisted.data["checkpoint_seq"] >= 2

        reopened = await _open(app)
        session = app.sessions.peek(reopened)
        assert session.checkpoint_seq >= 2
        third = await _checkpoint(app, reopened)
        assert third > session.checkpoint_seq - 1
        assert third >= 3

        loaded = app.state.load_checkpoint("p1", now_ms=app.clock.now_ms())
        assert loaded is not None
        names = {cookie.name for cookie in loaded.state.cookies}
        assert {"sid", "live", "disk"}.issubset(names)
        seqs = [1, int(persisted.data["checkpoint_seq"]), third]
        assert seqs == sorted(set(seqs))
    finally:
        await app.close()


async def test_expire_due_skips_a_busy_session(tmp_path: Path) -> None:
    app, clock = await _app(tmp_path, _page())
    try:
        session_id = await _open(app)
        session = app.sessions.peek(session_id)
        session.max_lifetime_ms = 10
        clock.advance(20)
        session.state = "active"
        session.in_flight = 1
        assert await app.checkpoints.expire_due(app.sessions, now_ms=clock.now_ms()) == []
        session.in_flight = 0
        assert await app.checkpoints.expire_due(app.sessions, now_ms=clock.now_ms()) == [session_id]
    finally:
        await app.close()


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("page_read", {"mode": "observe", "bogus": 1}),
        ("page_nav", {"action": "reload", "bogus": 1}),
        ("page_act", {"actions": [{"type": "press", "key": "Tab"}], "bogus": 1}),
        ("page_storage", {"action": "cookie_list", "bogus": 1}),
    ],
)
async def test_unknown_arguments_are_rejected(
    tmp_path: Path, tool: str, args: dict[str, object]
) -> None:
    app, _clock = await _app(tmp_path, _page())
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(tool, {**args, "session_id": session_id})
        assert _code(result) is ErrorCode.TOOL_ACTION_INVALID
    finally:
        await app.close()


def test_config_guard_central_owner_panics_in_protected_envs() -> None:
    assert dangerous_flags(
        {"PAGEHAND_TESTING_MODE": "1", "DEV_BYPASS": "true", "PAGEHAND_HEADLESS": "true"}
    ) == (
        "DEV_BYPASS",
        "PAGEHAND_TESTING_MODE",
    )
    with pytest.raises(PageHandError) as refused:
        load_config({"PAGEHAND_APP_ENV": "production", "PAGEHAND_TESTING_MODE": "1"})
    assert refused.value.code is ErrorCode.CONFIG_INVALID
    staging = load_config({"PAGEHAND_APP_ENV": "staging", "PAGEHAND_DEV_KEYS": "false"})
    assert staging.app_env == "staging"


async def test_otp_extract_is_masked_and_the_artifact_never_contains_it(
    tmp_path: Path,
) -> None:
    raw = "654321"
    page = _page(rows=[{"otp": raw}])
    app, _clock = await _app(tmp_path, page, bounds=Bounds(artifact_inline_rows=0))
    try:
        session_id = await _open(app)
        schema = {
            "kind": "table",
            "root": "table#rows",
            "row": "tr",
            "fields": [{"name": "otp", "selector": "td"}],
        }
        extracted = await app.tools.dispatch(
            "page_extract", {"session_id": session_id, "schema": schema}
        )
        assert extracted.ok is True, extracted.error
        assert extracted.data is not None
        assert extracted.data["rows"][0]["values"]["otp"] == "***"
        assert raw not in json.dumps(extracted.data)

        collected = await app.tools.dispatch(
            "page_collect",
            {"session_id": session_id, "schema": schema, "max_pages": 1},
        )
        assert collected.ok is True, collected.error
        assert collected.data is not None
        artifact = collected.data["artifact"]
        assert isinstance(artifact, dict)
        path = Path(str(artifact["path"]))
        assert path.is_file()
        assert raw not in path.read_text(encoding="utf-8")
    finally:
        await app.close()


async def test_ephemeral_localstorage_is_restored_on_the_first_goto(tmp_path: Path) -> None:
    first_page = FakePage(
        url=f"{ORIGIN}/home",
        local_storage={ORIGIN: {"theme": "dark"}},
    )
    first, _clock = await _app(tmp_path, first_page)
    try:
        session_id = await _open(first)
        assert await _checkpoint(first, session_id) == 1
        await first.tools.dispatch("page_session", {"action": "close", "session_id": session_id})
    finally:
        await first.close()

    second_page = FakePage(url="about:blank")
    second, _clock = await _app(tmp_path, second_page)
    try:
        session_id = await _open(second)
        assert second_page.local_storage == {}
        navigated = await second.tools.dispatch(
            "page_nav", {"action": "goto", "session_id": session_id, "url": f"{ORIGIN}/home"}
        )
        assert navigated.ok is True, navigated.error
        assert second_page.local_storage[ORIGIN] == {"theme": "dark"}
    finally:
        await second.close()


async def test_reload_state_applies_a_newer_disk_checkpoint_once(tmp_path: Path) -> None:
    app, _clock = await _app(tmp_path, _page())
    try:
        session_id = await _open(app)
        assert await _checkpoint(app, session_id) == 1
        persisted = await app.tools.dispatch(
            "page_storage",
            {
                "action": "cookie_set",
                "profile_id": "p1",
                "cookie": _cookie("disk", "b"),
                "allow_persisted": True,
            },
        )
        assert persisted.ok is True, persisted.error
        assert persisted.data is not None
        newer = int(persisted.data["checkpoint_seq"])
        assert newer == 2

        reloaded = await app.tools.dispatch(
            "page_session", {"action": "reload_state", "session_id": session_id}
        )
        assert reloaded.ok is True, reloaded.error
        assert reloaded.data is not None
        assert reloaded.data["reloaded"] is True
        assert reloaded.data["checkpoint_seq"] == newer

        again = await app.tools.dispatch(
            "page_session", {"action": "reload_state", "session_id": session_id}
        )
        assert again.ok is True, again.error
        assert again.data is not None
        assert again.data["reloaded"] is False
        assert again.data["reason"] == "already_current"
    finally:
        await app.close()


async def test_reload_state_refuses_missing_and_pre_rotation_blobs(tmp_path: Path) -> None:
    app, _clock = await _app(tmp_path, _page())
    try:
        ensured = await app.tools.dispatch("page_profile", {"action": "ensure", "name": "empty"})
        assert ensured.ok is True, ensured.error
        assert ensured.data is not None
        empty_id = str(ensured.data["profile"]["profile_id"])
        empty_session = await _open(app, empty_id)
        missing = await app.tools.dispatch(
            "page_session", {"action": "reload_state", "session_id": empty_session}
        )
        assert _code(missing) is ErrorCode.CHECKPOINT_FAILED
        await app.tools.dispatch("page_session", {"action": "close", "session_id": empty_session})

        session_id = await _open(app, "rotated")
        assert await _checkpoint(app, session_id) == 1
        await app.tools.dispatch("page_session", {"action": "close", "session_id": session_id})
        await app.tools.dispatch("page_profile", {"action": "rotate_auth", "profile_id": "rotated"})
        reopened = await _open(app, "rotated")
        stale = await app.tools.dispatch(
            "page_session", {"action": "reload_state", "session_id": reopened}
        )
        assert _code(stale) is ErrorCode.AUTH_STALE
    finally:
        await app.close()


async def test_reload_state_without_a_state_backend_is_named(tmp_path: Path) -> None:
    clock = FakeClock()
    app = await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(_page()),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_session", {"action": "reload_state", "session_id": session_id}
        )
        assert _code(result) is ErrorCode.CHECKPOINT_FAILED
    finally:
        await app.close()


async def test_storage_scope_branches_are_explicit(tmp_path: Path) -> None:
    app, _clock = await _app(tmp_path, _page())
    try:
        session_id = await _open(app)
        persisted = await app.tools.dispatch(
            "page_storage",
            {
                "action": "cookie_list",
                "session_id": session_id,
                "live": False,
                "allow_persisted": True,
            },
        )
        assert persisted.ok is True, persisted.error
        assert persisted.data is not None
        assert persisted.data["live_source"] == "persisted"

        default_live = await app.tools.dispatch(
            "page_storage",
            {"action": "cookie_list", "profile_id": "p1"},
        )
        assert default_live.ok is True, default_live.error
        assert default_live.data is not None
        assert default_live.data["live_source"] == "live"

        live = await app.tools.dispatch(
            "page_storage",
            {"action": "cookie_list", "profile_id": "p1", "live": True},
        )
        assert live.ok is True, live.error
        assert live.data is not None
        assert live.data["live_source"] == "live"

        await app.tools.dispatch("page_session", {"action": "close", "session_id": session_id})
        missing = await app.tools.dispatch(
            "page_storage",
            {"action": "cookie_list", "profile_id": "p1", "live": True},
        )
        assert _code(missing) is ErrorCode.SESSION_NOT_FOUND
    finally:
        await app.close()


async def test_checkpoint_refuses_a_session_whose_epoch_lags_the_profile(
    tmp_path: Path,
) -> None:
    app, _clock = await _app(tmp_path, _page())
    try:
        ensured = await app.tools.dispatch("page_profile", {"action": "ensure", "name": "epoch"})
        assert ensured.ok is True, ensured.error
        assert ensured.data is not None
        profile_id = str(ensured.data["profile"]["profile_id"])
        session_id = await _open(app, profile_id)
        profile = app.profiles.get(profile_id)
        store = app.profiles._store  # noqa: SLF001 - test drives the epoch owner directly
        store.save(profile.rotate_auth(app.clock.now_ms()))
        stale = await app.tools.dispatch(
            "page_session", {"action": "checkpoint", "session_id": session_id}
        )
        assert _code(stale) is ErrorCode.AUTH_STALE
        app.sessions.peek(session_id).auth_epoch = app.profiles.get(profile_id).auth_epoch
    finally:
        await app.close()


async def test_expire_due_rechecks_busy_after_the_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, clock = await _app(tmp_path, _page())
    try:
        session_id = await _open(app)
        session = app.sessions.peek(session_id)
        session.max_lifetime_ms = 10
        clock.advance(20)

        async def busy_force(*_args: object, **_kwargs: object) -> object:
            session.in_flight = 1
            return None

        monkeypatch.setattr(app.checkpoints, "force", busy_force)
        assert await app.checkpoints.expire_due(app.sessions, now_ms=clock.now_ms()) == []
        session.in_flight = 0
    finally:
        await app.close()
