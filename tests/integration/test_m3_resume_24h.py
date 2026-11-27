"""M3-S2 — 24h profile survival: cookies + IDB carrier + no default expiry."""

from __future__ import annotations

import json
from pathlib import Path

from pagehand.composition import build_app
from pagehand.config import Config
from pagehand.domain.state import Carrier
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock
from tests.fakes.keys import FakeKeyBackend

DAY_MS = 24 * 60 * 60 * 1_000
COOKIE = {
    "name": "sid",
    "value": "day-long-secret",
    "domain": "app.test",
    "path": "/",
    "expires": 1_900_000_000,
    "httpOnly": True,
    "secure": True,
    "sameSite": "Lax",
}


def _config(tmp_path: Path, *, mode: str = "persistent") -> Config:
    return Config(
        real_io=False,
        durable_profiles=True,
        db_path=tmp_path / "pagehand.db",
        persistent_root=tmp_path / "profiles",
        context_mode=mode,
    )


def _page() -> FakePage:
    return FakePage(
        url="https://app.test/inbox",
        cookies_state=[dict(COOKIE)],
        local_storage={"https://app.test": {"session": "kept"}},
        session_storage={"draft": "tab-only"},
        idb_names=["app-db"],
        cache_names=["sw-v1"],
    )


async def test_t404_profile_state_survives_24h_rebuild(tmp_path: Path) -> None:
    clock = FakeClock()
    config = _config(tmp_path)
    page = _page()
    first = await build_app(
        config, driver=FakeBrowserDriver(page), clock=clock, key_backend=FakeKeyBackend()
    )
    profile_id = ""
    try:
        opened = await first.tools.dispatch(
            "page_session", {"action": "open", "profile_name": "alpha"}
        )
        assert opened.ok is True
        assert opened.data is not None
        profile_id = str(opened.data["session"]["profile_id"])
        session_id = str(opened.data["session"]["session_id"])
        assert opened.data["session"]["context_mode"] == "persistent"
        checkpoint = await first.tools.dispatch(
            "page_session", {"action": "checkpoint", "session_id": session_id}
        )
        assert checkpoint.ok is True
        assert checkpoint.data is not None
        assert checkpoint.data["checkpoint_seq"] == 1
        assert checkpoint.data["consistent"] is True
        assert (tmp_path / "profiles" / profile_id).is_dir()
    finally:
        await first.close()

    db_bytes = (tmp_path / "pagehand.db").read_bytes()
    assert b"day-long-secret" not in db_bytes
    clock.advance(DAY_MS)
    second = await build_app(
        Config(
            real_io=False,
            durable_profiles=True,
            db_path=tmp_path / "pagehand.db",
            persistent_root=tmp_path / "profiles",
            context_mode="persistent",
        ),
        driver=FakeBrowserDriver(_page()),
        clock=clock,
        key_backend=FakeKeyBackend(),
    )
    try:
        listed = {item["name"]: item for item in second.profiles.list()}
        assert "alpha" in listed
        assert listed["alpha"]["status"] == "created"
        recovered = await second.tools.dispatch(
            "page_session", {"action": "recover", "profile_id": profile_id}
        )
        assert recovered.ok is True
        assert recovered.data is not None
        assert recovered.data["recovered"] is True
        assert recovered.data["checkpoint_seq"] == 2
        assert recovered.data["last_url"] == "https://app.test/inbox"
        assert recovered.data["warnings"]
        assert "AUTH_REQUIRED" not in json.dumps(recovered.data)
        assert "SESSION_EXPIRED" not in json.dumps(recovered.data)
        loaded = second.checkpoints.recover(profile_id, now_ms=clock.now_ms())
        assert loaded is not None
        assert loaded.state.cookies[0].value == "day-long-secret"
        assert loaded.state.cookies[0].http_only is True
        assert loaded.state.origins[0].local == {"session": "kept"}
        assert loaded.state.origins[0].session == {}
        assert loaded.state.idb.carrier is Carrier.PERSISTENT
        assert loaded.state.idb.names == ("app-db",)
        assert loaded.state.caches.names == ("sw-v1",)
        assert loaded.lag_ms >= 0
        durability = "sqlite" if (tmp_path / "pagehand.db").is_file() else "memory"
        assert durability == "sqlite"
        reopened = await second.tools.dispatch(
            "page_session", {"action": "open", "profile_name": "alpha"}
        )
        assert reopened.ok is True
        assert reopened.data is not None
    finally:
        await second.close()


async def test_t405_ephemeral_profile_reports_unsupported_carrier_after_24h(
    tmp_path: Path,
) -> None:
    clock = FakeClock()
    first = await build_app(
        _config(tmp_path, mode="ephemeral"),
        driver=FakeBrowserDriver(_page()),
        clock=clock,
        key_backend=FakeKeyBackend(),
    )
    profile_id = ""
    try:
        opened = await first.tools.dispatch(
            "page_session", {"action": "open", "profile_name": "alpha"}
        )
        assert opened.data is not None
        profile_id = str(opened.data["session"]["profile_id"])
    finally:
        await first.close()
    clock.advance(DAY_MS)
    second = await build_app(
        _config(tmp_path, mode="ephemeral"),
        driver=FakeBrowserDriver(_page()),
        clock=clock,
        key_backend=FakeKeyBackend(),
    )
    try:
        loaded = second.checkpoints.recover(profile_id, now_ms=clock.now_ms())
        assert loaded is not None
        assert loaded.state.cookies[0].value == "day-long-secret"
        assert loaded.state.idb.carrier is Carrier.UNSUPPORTED
        assert loaded.state.idb.reason
    finally:
        await second.close()


async def test_t406_close_without_state_backend_still_closes_cleanly(tmp_path: Path) -> None:
    clock = FakeClock()
    app = await build_app(Config(real_io=False), driver=FakeBrowserDriver(_page()), clock=clock)
    try:
        opened = await app.tools.dispatch(
            "page_session", {"action": "open", "profile_name": "alpha"}
        )
        assert opened.ok is True
        assert app.checkpoints.enabled is False
        listed = await app.tools.dispatch("page_session", {"action": "list"})
        assert listed.data is not None
        assert len(listed.data["sessions"]) == 1
    finally:
        await app.close()


async def test_t407_session_actions_pin_touch_recover_resume_and_close(tmp_path: Path) -> None:
    clock = FakeClock()
    config = _config(tmp_path)
    app = await build_app(
        config, driver=FakeBrowserDriver(_page()), clock=clock, key_backend=FakeKeyBackend()
    )
    try:
        opened = await app.tools.dispatch(
            "page_session", {"action": "open", "profile_name": "alpha"}
        )
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        touched = await app.tools.dispatch(
            "page_session", {"action": "touch", "session_id": session_id}
        )
        assert touched.ok is True
        pinned = await app.tools.dispatch(
            "page_session", {"action": "pin", "session_id": session_id, "ttl_ms": 1_000}
        )
        assert pinned.data is not None
        assert pinned.data["session"]["pinned_until_ms"] == clock.now_ms() + 1_000
        missing = await app.tools.dispatch("page_session", {"action": "recover"})
        assert missing.error is not None
        empty = await app.tools.dispatch(
            "page_session", {"action": "recover", "profile_id": "absent"}
        )
        assert empty.data is not None
        assert empty.data["recovered"] is False
        checkpoint = await app.tools.dispatch(
            "page_session", {"action": "checkpoint", "session_id": session_id}
        )
        assert checkpoint.data["checkpoint_seq"] == 1
        await app.sessions.suspend(session_id, now_ms=clock.now_ms())
        resumed = await app.tools.dispatch(
            "page_session", {"action": "resume", "session_id": session_id}
        )
        assert resumed.data is not None
        assert resumed.data["recovered"] is True
        closed = await app.tools.dispatch(
            "page_session", {"action": "close", "session_id": session_id}
        )
        assert closed.ok is True
    finally:
        await app.close()
