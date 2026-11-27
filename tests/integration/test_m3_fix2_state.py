"""M3-FIX2 — rotation quarantine, suspended attach, secret identity and TTL scope."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from pagehand.application.dispatch import digest_payload
from pagehand.composition import App, build_app
from pagehand.config import Config, Toolset
from pagehand.domain.checkpoint import SessionPhase
from pagehand.domain.errors import ErrorCode
from pagehand.domain.model import Attributes, Element, ElementState
from pagehand.interfaces.mcp.contract import ToolResult
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.secrets import FakeSecretSource

ORIGIN = "https://app.test"
OTP = "123456"


def _element(
    element_id: str = "el_pw",
    name: str | None = "password",
    type_attr: str = "password",
) -> Element:
    return Element(
        id=element_id,
        ref=1,
        kind="input",
        role="textbox",
        tag="input",
        name=name or "",
        text="",
        state=ElementState(),
        attributes=Attributes(name=name, type=type_attr),
        selector=f"#{element_id}",
    )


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


async def _app(
    tmp_path: Path, page: FakePage | None = None
) -> tuple[App, FakeClock, FakePage, FakeSecretSource]:
    clock = FakeClock()
    resolved = page or FakePage(
        url=f"{ORIGIN}/login",
        elements=(
            _element(),
            _element("el_email", "email", "email"),
            _element("el_plain", None, "text"),
        ),
    )
    source = FakeSecretSource({"env:SITE_PASSWORD": OTP})
    app = await build_app(
        _config(tmp_path),
        driver=FakeBrowserDriver(resolved),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        secret_source=source,
    )
    return app, clock, resolved, source


def _error(result: ToolResult) -> str:
    assert result.ok is False
    assert result.error is not None
    return str(result.error["code"])


async def _open(app: App, profile: str = "p1") -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": profile})
    assert opened.ok is True, opened.error
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


def _cookie(value: str) -> dict[str, object]:
    return {
        "name": "sid",
        "value": value,
        "domain": "app.test",
        "path": "/",
        "expires": -1,
        "httpOnly": True,
        "secure": True,
        "sameSite": "Lax",
    }


async def test_post_rotation_checkpoint_never_re_stamps_old_disk_credentials(
    tmp_path: Path,
) -> None:
    app, _clock, _page, _source = await _app(tmp_path)
    try:
        session_id = await _open(app, "rotate")
        written = await app.tools.dispatch(
            "page_storage",
            {"action": "cookie_set", "session_id": session_id, "cookie": _cookie("pre-rotation")},
        )
        assert written.ok is True, written.error
        await app.tools.dispatch("page_session", {"action": "close", "session_id": session_id})
        # A closed ephemeral context is discarded: the reopened page starts empty.
        app.driver.page.cookies_state.clear()  # type: ignore[attr-defined]

        rotated = await app.tools.dispatch(
            "page_profile", {"action": "rotate_auth", "profile_id": "rotate"}
        )
        assert rotated.ok is True, rotated.error
        stale = await app.tools.dispatch(
            "page_session", {"action": "recover", "profile_id": "rotate"}
        )
        assert _error(stale) == ErrorCode.AUTH_STALE

        reopened = await _open(app, "rotate")
        session = app.sessions.peek(reopened)
        assert session.hydrated is False
        before_checkpoint = await app.tools.dispatch(
            "page_storage",
            {
                "action": "state_prune",
                "profile_id": "rotate",
                "origins": [],
                "carriers": [],
                "allow_persisted": True,
            },
        )
        assert _error(before_checkpoint) == ErrorCode.AUTH_STALE

        checkpoint = await app.tools.dispatch(
            "page_session", {"action": "checkpoint", "session_id": reopened}
        )
        assert checkpoint.ok is True, checkpoint.error
        refused = await app.tools.dispatch(
            "page_session", {"action": "recover", "profile_id": "rotate"}
        )
        assert _error(refused) == ErrorCode.AUTH_STALE
        loaded = app.state.load_checkpoint("rotate", now_ms=app.clock.now_ms())
        assert loaded is not None
        assert loaded.checkpoint.auth_epoch == 1
        assert loaded.state.cookies == ()
        listed = await app.tools.dispatch(
            "page_storage",
            {"action": "cookie_list", "profile_id": "rotate", "allow_persisted": True},
        )
        assert listed.ok is True and listed.data is not None
        assert listed.data["cookies"] == []
    finally:
        await app.close()


async def test_attach_to_suspended_is_resumable_and_reads_are_rejected(
    tmp_path: Path,
) -> None:
    app, _clock, page, _source = await _app(tmp_path)
    try:
        session_id = await _open(app)
        await app.sessions.suspend(session_id)
        session = app.sessions.peek(session_id)
        assert session.phase() is SessionPhase.SUSPENDED
        assert page.closed is True

        attached = await app.tools.dispatch(
            "page_session",
            {"action": "open", "profile_id": "p1", "attach": True},
        )
        assert _error(attached) == ErrorCode.SESSION_PAUSED
        assert attached.error is not None
        assert attached.error["details"]["recoverable"] is True

        read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        assert _error(read) == ErrorCode.SESSION_PAUSED
        acted = await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "press", "key": "Tab"}]},
        )
        assert _error(acted) == ErrorCode.SESSION_PAUSED

        resumed = await app.tools.dispatch(
            "page_session", {"action": "resume", "session_id": session_id}
        )
        assert resumed.ok is True, resumed.error
        assert app.sessions.peek(session_id).phase() is SessionPhase.ACTIVE
        read_after = await app.tools.dispatch(
            "page_read", {"mode": "observe", "session_id": session_id}
        )
        assert read_after.ok is True, read_after.error
    finally:
        await app.close()


async def test_secret_fill_digest_is_opaque_and_field_bound_to_the_element(
    tmp_path: Path,
) -> None:
    app, _clock, _page, _source = await _app(tmp_path)
    try:
        session_id = await _open(app)
        added = await app.tools.dispatch(
            "page_secret",
            {
                "action": "add",
                "source": "env",
                "name": "SITE_PASSWORD",
                "allowed_origins": [ORIGIN],
                "allowed_fields": ["password"],
            },
        )
        assert added.ok is True, added.error
        assert added.data is not None
        handle = str(added.data["handle"])

        lying = await app.tools.dispatch(
            "page_secret",
            {
                "action": "fill",
                "handle": handle,
                "session_id": session_id,
                "element_id": "el_email",
                "field": "password",
            },
        )
        assert _error(lying) == ErrorCode.SECRET_HANDLE_INVALID
        assert lying.error is not None
        assert lying.error["details"]["resolved"] == "email"

        filled = await app.tools.dispatch(
            "page_secret",
            {"action": "fill", "handle": handle, "session_id": session_id, "element_id": "el_pw"},
        )
        assert filled.ok is True, filled.error

        connection = sqlite3.connect(tmp_path / "pagehand.db")
        connection.row_factory = sqlite3.Row
        try:
            row = connection.execute(
                "SELECT digest, key FROM dispatch_log WHERE key LIKE 'act:%' ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
        finally:
            connection.close()
        assert row is not None
        assert row["digest"] == digest_payload({"opaque": handle})
        assert OTP not in json.dumps(dict(row))
        assert OTP.encode() not in (tmp_path / "pagehand.db").read_bytes()

        unbound = await app.tools.dispatch(
            "page_secret",
            {
                "action": "add",
                "source": "env",
                "name": "SITE_PASSWORD",
                "allowed_origins": [ORIGIN],
                "allowed_fields": ["password"],
            },
        )
        assert unbound.ok is True and unbound.data is not None
        denied = await app.tools.dispatch(
            "page_secret",
            {
                "action": "fill",
                "handle": str(unbound.data["handle"]),
                "session_id": session_id,
                "element_id": "el_plain",
            },
        )
        assert _error(denied) == ErrorCode.SECRET_HANDLE_INVALID

        open_fields = await app.tools.dispatch(
            "page_secret",
            {
                "action": "add",
                "source": "env",
                "name": "SITE_PASSWORD",
                "allowed_origins": [ORIGIN],
            },
        )
        assert open_fields.ok is True and open_fields.data is not None
        anonymous = await app.tools.dispatch(
            "page_secret",
            {
                "action": "fill",
                "handle": str(open_fields.data["handle"]),
                "session_id": session_id,
                "element_id": "el_plain",
            },
        )
        assert anonymous.ok is True, anonymous.error
    finally:
        await app.close()


async def test_page_session_ttl_ms_is_scoped_to_pin(tmp_path: Path) -> None:
    app, _clock, _page, _source = await _app(tmp_path)
    try:
        rejected = await app.tools.dispatch(
            "page_session",
            {"action": "open", "profile_id": "p1", "ttl_ms": 1_000},
        )
        assert _error(rejected) == ErrorCode.TOOL_ACTION_INVALID
        assert rejected.error is not None
        assert rejected.error["details"]["scoped_to"] == ["pin"]

        session_id = await _open(app)
        pinned = await app.tools.dispatch(
            "page_session", {"action": "pin", "session_id": session_id, "ttl_ms": 1_000}
        )
        assert pinned.ok is True, pinned.error
        spec = (Path(__file__).resolve().parents[2] / "openapi" / "mcp-tools.yaml").read_text(
            encoding="utf-8"
        )
        assert "scoped to action=pin" in spec
    finally:
        await app.close()
