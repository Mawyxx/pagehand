"""Trace/audit contract on every response."""

from __future__ import annotations

from pagehand.composition import App


async def test_every_response_has_audit_and_trace(app: App) -> None:
    opened = await app.tools.dispatch("page_session", {"action": "open"})
    assert opened.meta["audit_seq"] == 1
    assert opened.meta["session_id"]
    session_id = str(opened.meta["session_id"])
    read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
    assert read.meta["audit_seq"] == 2
    assert read.meta["trace_seq"] == 0
    assert read.meta["session_id"] == session_id


async def test_error_response_is_audited(app: App) -> None:
    before = app.audit.seq
    result = await app.tools.dispatch("page_session", {"action": "bogus"})
    assert result.ok is False
    assert app.audit.seq == before + 1
    assert result.meta["audit_seq"] == app.audit.seq


async def test_page_meta_history_returns_audit(app: App) -> None:
    await app.tools.dispatch("page_capabilities", {})
    history = await app.tools.dispatch("page_meta", {"mode": "history"})
    assert history.ok is True
    assert history.data is not None
    rows = history.data["history"]
    assert isinstance(rows, list)
    assert rows
    assert rows[0]["tool"] == "page_capabilities"
