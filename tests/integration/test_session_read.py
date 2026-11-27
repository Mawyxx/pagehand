"""T-127 / T-107 integration — open, navigate, read, wait, close."""

from __future__ import annotations

from pagehand.composition import App
from pagehand.domain.errors import ErrorCode


async def _open(app: App) -> str:
    result = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "p1"})
    assert result.ok is True
    assert result.data is not None
    return str(result.data["session"]["session_id"])


async def test_navigate_then_read_returns_page_and_navigation(app: App) -> None:
    session_id = await _open(app)
    navigated = await app.tools.dispatch(
        "page_nav",
        {"action": "goto", "session_id": session_id, "url": "https://example.com/next"},
    )
    assert navigated.ok is True
    assert navigated.data is not None
    assert navigated.data["navigation"]["to_url"] == "https://example.com/next"
    assert navigated.data["page"]["url"] == "https://example.com/next"

    read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
    assert read.ok is True
    assert read.data is not None
    assert read.data["page"]["untrusted"] is True
    assert read.data["page"]["text"]["total_chars"] > 0


async def test_text_mode_returns_bounded_chunk_and_cursor(app: App) -> None:
    session_id = await _open(app)
    read = await app.tools.dispatch(
        "page_read",
        {"mode": "text", "session_id": session_id, "max_chars": 5},
    )
    assert read.ok is True
    assert read.data is not None
    assert len(str(read.data["text"])) <= 5
    assert read.data["truncated"] is True
    assert read.data["cursor"]


async def test_wait_selector_success(app: App) -> None:
    session_id = await _open(app)
    waited = await app.tools.dispatch(
        "page_wait_for",
        {"session_id": session_id, "condition": "selector=.ready"},
    )
    assert waited.ok is True
    assert waited.data is not None
    assert waited.data["matched"] is True


async def test_wait_selector_timeout_is_named(app: App) -> None:
    session_id = await _open(app)
    waited = await app.tools.dispatch(
        "page_wait_for",
        {"session_id": session_id, "condition": "selector=.missing"},
    )
    assert waited.ok is False
    assert waited.error is not None
    assert waited.error["code"] == ErrorCode.WAIT_TIMEOUT


async def test_bounds_are_enforced_at_tool_boundary(app: App) -> None:
    session_id = await _open(app)
    read = await app.tools.dispatch(
        "page_read",
        {"mode": "observe", "session_id": session_id, "max_elements": 0},
    )
    assert read.ok is False
    assert read.error is not None
    assert read.error["code"] == ErrorCode.LIMIT_EXCEEDED


async def test_second_open_on_same_profile_is_profile_busy(app: App) -> None:
    await _open(app)
    second = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "p1"})
    assert second.ok is False
    assert second.error is not None
    assert second.error["code"] == ErrorCode.PROFILE_BUSY


async def test_text_unavailable_is_named(app: App, page) -> None:
    page.text_unavailable_reason = "page_loading"
    session_id = await _open(app)
    read = await app.tools.dispatch("page_read", {"mode": "text", "session_id": session_id})
    assert read.ok is False
    assert read.error is not None
    assert read.error["code"] == ErrorCode.TEXT_UNAVAILABLE
