"""T-340 / T-341 — MCP tool surface and dispatch validation."""

from __future__ import annotations

from pagehand.composition import App
from pagehand.domain.errors import ErrorCode
from pagehand.interfaces.mcp.contract import TOOLS, tools_for


async def test_capabilities_lists_registered_tools(app: App) -> None:
    result = await app.tools.dispatch("page_capabilities", {})
    assert result.ok is True
    assert result.data is not None
    assert result.data["toolset"] == "core"
    assert "page_read" in result.data["tools"]


async def test_unknown_tool_is_tool_disabled(app: App) -> None:
    result = await app.tools.dispatch("page_missing", {})
    assert result.ok is False
    assert result.error is not None
    assert result.error["code"] == ErrorCode.TOOL_DISABLED


async def test_unknown_action_is_tool_action_invalid(app: App) -> None:
    result = await app.tools.dispatch("page_session", {"action": "bogus"})
    assert result.ok is False
    assert result.error is not None
    assert result.error["code"] == ErrorCode.TOOL_ACTION_INVALID
    assert "open" in result.error["details"]["allowed"]


async def test_session_open_list_close(app: App) -> None:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "p1"})
    assert opened.ok is True
    assert opened.data is not None
    session_id = opened.data["session"]["session_id"]
    listed = await app.tools.dispatch("page_session", {"action": "list"})
    assert listed.data is not None
    assert len(listed.data["sessions"]) == 1
    closed = await app.tools.dispatch("page_session", {"action": "close", "session_id": session_id})
    assert closed.ok is True


async def test_tool_registry_contains_m0_surface(app: App) -> None:
    for name in (
        "page_session",
        "page_nav",
        "page_read",
        "page_act",
        "page_invoke",
        "page_wait_for",
        "page_extract",
        "page_task",
        "page_foreach",
        "page_collect",
        "page_job",
        "page_reconcile",
        "page_tabs",
        "page_handoff",
        "page_meta",
        "page_capabilities",
    ):
        assert name in TOOLS
    assert len(tools_for("core")) == 16
    assert len(tools_for("state")) == 19
