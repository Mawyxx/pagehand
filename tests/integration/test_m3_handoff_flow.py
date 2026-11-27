"""M3-S4 — end-to-end handoff through the MCP tools (T-312…T-339, T-387/388)."""

from __future__ import annotations

import json
from pathlib import Path

from pagehand.composition import App, build_app
from pagehand.config import Autonomy, Config, Toolset
from pagehand.domain.errors import ErrorCode
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.handoff import FakeConsole, FakeTimer, FakeTokenSource
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.storage import FakeStorageOps

TIMEOUT_MS = 1_000
RESULT_TTL_MS = 300


async def _app(tmp_path: Path, page: FakePage | None = None) -> tuple[App, FakeConsole, FakeTimer]:
    clock = FakeClock()
    console = FakeConsole()
    timer = FakeTimer()
    app = await build_app(
        Config(
            real_io=False,
            durable_profiles=True,
            db_path=tmp_path / "pagehand.db",
            autonomy=Autonomy.ASSISTED,
            toolset=Toolset.STATE,
            handoff_timeout_ms=TIMEOUT_MS,
            handoff_result_ttl_ms=RESULT_TTL_MS,
        ),
        driver=FakeBrowserDriver(page or FakePage(url="https://app.test/")),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
        console=console,
        timer=timer,
        tokens=FakeTokenSource(),
    )
    return app, console, timer


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_name": "work"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def test_t312_to_t313_pause_blocks_then_return_resumes(tmp_path: Path) -> None:
    app, console, _timer = await _app(tmp_path)
    try:
        session = await _open(app)
        request = await app.tools.dispatch(
            "page_handoff",
            {"action": "request", "session_id": session, "reason": "captcha", "wait": False},
        )
        assert request.ok is True, request.error
        assert request.data is not None
        assert request.data["state"] == "waiting_human"
        handoff_id = str(request.data["handoff_id"])
        for tool, args in (
            ("page_read", {"mode": "observe", "session_id": session}),
            ("page_act", {"session_id": session, "actions": [{"type": "press", "key": "Tab"}]}),
            (
                "page_extract",
                {
                    "session_id": session,
                    "schema": {"kind": "list", "root": "ul", "row": "li", "fields": []},
                },
            ),
        ):
            blocked = await app.tools.dispatch(tool, args)
            assert blocked.error is not None
            assert blocked.error["code"] == ErrorCode.SESSION_PAUSED
        status = await app.tools.dispatch(
            "page_handoff", {"action": "status", "handoff_id": handoff_id}
        )
        assert status.ok is True and status.data is not None
        assert status.data["state"] == "waiting_human"
        payload = await app.handoff.return_control(console.resume_token(handoff_id), note="done")
        assert payload["status"] == "completed"
        assert payload["human_note"] == "done"
        assert payload["checkpoint"]["checkpoint_seq"] >= 1
        resumed = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session})
        assert resumed.ok is True, resumed.error
    finally:
        await app.close()


async def test_t314_timeout_is_recoverable_without_stale_busy(tmp_path: Path) -> None:
    app, _console, timer = await _app(tmp_path)
    try:
        session = await _open(app)
        request = await app.tools.dispatch(
            "page_handoff",
            {"action": "request", "session_id": session, "wait": False},
        )
        assert request.data is not None
        handoff_id = str(request.data["handoff_id"])
        app.clock.advance(TIMEOUT_MS + 1)
        timer.fire()
        status = await app.tools.dispatch(
            "page_handoff", {"action": "status", "handoff_id": handoff_id}
        )
        assert status.data is not None and status.data["state"] == "timeout"
        attached = await app.tools.dispatch(
            "page_handoff", {"action": "attach", "handoff_id": handoff_id}
        )
        assert attached.error is not None
        assert attached.error["code"] == ErrorCode.HANDOFF_TIMEOUT
        resumed = await app.tools.dispatch(
            "page_session", {"action": "resume", "session_id": session}
        )
        assert resumed.ok is True, resumed.error
        fresh = await app.tools.dispatch(
            "page_handoff",
            {"action": "request", "session_id": session, "wait": False},
        )
        assert fresh.ok is True, fresh.error
        assert fresh.data is not None
        await app.tools.dispatch(
            "page_handoff", {"action": "cancel", "handoff_id": fresh.data["handoff_id"]}
        )
    finally:
        await app.close()


async def test_t335_to_t337_detach_attach_and_result_expiry(tmp_path: Path) -> None:
    app, console, timer = await _app(tmp_path)
    try:
        session = await _open(app)
        request = await app.tools.dispatch(
            "page_handoff",
            {"action": "request", "session_id": session, "wait": False},
        )
        assert request.data is not None
        handoff_id = str(request.data["handoff_id"])
        app.clock.advance(TIMEOUT_MS + 1)
        timer.fire()
        within = await app.tools.dispatch(
            "page_handoff", {"action": "attach", "handoff_id": handoff_id}
        )
        assert within.error is not None and within.error["code"] == ErrorCode.HANDOFF_TIMEOUT
        app.clock.advance(RESULT_TTL_MS + 1)
        expired = await app.tools.dispatch(
            "page_handoff", {"action": "attach", "handoff_id": handoff_id}
        )
        assert expired.error is not None
        assert expired.error["code"] == ErrorCode.HANDOFF_RESULT_EXPIRED
        assert console.requests
    finally:
        await app.close()


async def test_t388_pause_alias_and_close_are_allowed_while_paused(tmp_path: Path) -> None:
    app, console, _timer = await _app(tmp_path)
    try:
        session = await _open(app)
        paused = await app.tools.dispatch(
            "page_session", {"action": "pause", "session_id": session, "reason": "mfa"}
        )
        assert paused.ok is True, paused.error
        assert paused.data is not None
        assert paused.data["state"] == "waiting_human"
        handoff_id = str(paused.data["handoff_id"])
        closed = await app.tools.dispatch(
            "page_session", {"action": "close", "session_id": session}
        )
        assert closed.ok is True, closed.error
        await app.handoff.cancel(handoff_id=handoff_id)
        assert console.requests
    finally:
        await app.close()


async def test_t319_note_never_reaches_audit_or_sqlite(tmp_path: Path) -> None:
    app, console, _timer = await _app(tmp_path)
    try:
        session = await _open(app)
        request = await app.tools.dispatch(
            "page_handoff",
            {"action": "request", "session_id": session, "wait": False},
        )
        assert request.data is not None
        handoff_id = str(request.data["handoff_id"])
        note = "password=hunter2"
        payload = await app.handoff.return_control(console.resume_token(handoff_id), note=note)
        assert payload["human_note"] == note
        assert note not in json.dumps(app.audit.tail())
        assert note.encode() not in (tmp_path / "pagehand.db").read_bytes()
    finally:
        await app.close()
