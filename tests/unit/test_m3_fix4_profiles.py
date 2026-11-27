"""M3-FIX4 — auth rotation revokes the persistent home (P0/T-401)."""

from __future__ import annotations

from pathlib import Path

import pytest

from pagehand.composition import App, build_app
from pagehand.config import Autonomy, Config, Toolset
from pagehand.domain.errors import ErrorCode
from pagehand.interfaces.mcp.contract import TOOLS, ToolResult
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.storage import FakeStorageOps


def _config(tmp_path: Path, *, context_mode: str) -> Config:
    return Config(
        real_io=False,
        durable_profiles=True,
        db_path=tmp_path / "pagehand.db",
        persistent_root=tmp_path / "profiles",
        context_mode=context_mode,
        autonomy=Autonomy.ASSISTED,
        toolset=Toolset.STATE,
    )


async def _app(tmp_path: Path, *, context_mode: str = "persistent") -> tuple[App, FakePage]:
    clock = FakeClock()
    page = FakePage(url="https://app.test/")
    app = await build_app(
        _config(tmp_path, context_mode=context_mode),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
    )
    return app, page


def _code(result: ToolResult) -> ErrorCode:
    assert result.ok is False
    assert result.error is not None
    return ErrorCode(str(result.error["code"]))


async def _open(app: App, profile_id: str = "persist") -> tuple[str, str]:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": profile_id})
    assert opened.ok is True, opened.error
    assert opened.data is not None
    session = opened.data["session"]
    return str(session["session_id"]), str(session["profile_id"])


async def test_rotate_auth_wipes_the_persistent_home(tmp_path: Path) -> None:
    app, _page = await _app(tmp_path)
    try:
        session_id, profile_id = await _open(app)
        home = tmp_path / "profiles" / profile_id
        assert home.is_dir()
        (home / "Cookies").write_text("persistent-cookie", encoding="utf-8")
        checkpoint = await app.tools.dispatch(
            "page_session", {"action": "checkpoint", "session_id": session_id}
        )
        assert checkpoint.ok is True, checkpoint.error
        await app.tools.dispatch("page_session", {"action": "close", "session_id": session_id})

        rotated = await app.tools.dispatch(
            "page_profile", {"action": "rotate_auth", "profile_id": profile_id}
        )
        assert rotated.ok is True, rotated.error
        assert rotated.data is not None
        assert rotated.data["persistent_home_cleared"] is True
        assert not home.exists()

        reopened_session, _ = await _open(app, profile_id)
        assert (home / "Cookies").exists() is False
        await app.tools.dispatch(
            "page_session", {"action": "close", "session_id": reopened_session}
        )
    finally:
        await app.close()


async def test_rotate_auth_aborts_when_the_home_cannot_be_cleared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _page = await _app(tmp_path)
    try:
        session_id, profile_id = await _open(app)
        await app.tools.dispatch("page_session", {"action": "close", "session_id": session_id})

        def refuse(_profile_id: str) -> None:
            raise OSError("locked by a live browser")

        monkeypatch.setattr(app.home, "remove", refuse)
        refused = await app.tools.dispatch(
            "page_profile", {"action": "rotate_auth", "profile_id": profile_id}
        )
        assert _code(refused) is ErrorCode.STATE_WRITE_FAILED
        assert app.profiles.get(profile_id).auth_epoch == 0
        assert (tmp_path / "profiles" / profile_id).is_dir()
    finally:
        await app.close()


async def test_rotate_auth_on_an_ephemeral_profile_reports_no_home(tmp_path: Path) -> None:
    app, _page = await _app(tmp_path, context_mode="ephemeral")
    try:
        session_id, profile_id = await _open(app)
        await app.tools.dispatch("page_session", {"action": "close", "session_id": session_id})
        rotated = await app.tools.dispatch(
            "page_profile", {"action": "rotate_auth", "profile_id": profile_id}
        )
        assert rotated.ok is True, rotated.error
        assert rotated.data is not None
        assert rotated.data["persistent_home_cleared"] is False
    finally:
        await app.close()


def test_page_profile_help_documents_rotate_auth() -> None:
    assert "rotate_auth" in TOOLS["page_profile"]
