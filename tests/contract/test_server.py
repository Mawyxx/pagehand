"""MCP server registration contract."""

from __future__ import annotations

from pagehand.composition import App
from pagehand.interfaces.mcp.server import build_server


async def test_server_registers_m0_tools(app: App) -> None:
    server = build_server(app)
    tools = await server.list_tools()
    names = {tool.name for tool in tools}
    expected = {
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
    }
    assert expected <= names
    assert len(expected) == 16
