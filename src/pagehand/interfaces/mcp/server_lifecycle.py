"""Lifecycle MCP handlers — session and handoff forwarding (split by size)."""

from __future__ import annotations

from typing import Any

from pagehand.composition import App
from pagehand.interfaces.mcp.contract import _clean


def lifecycle_handlers(app: App) -> dict[str, Any]:
    async def page_session(
        action: str,
        session_id: str = "",
        profile_id: str = "",
        profile_name: str = "",
        owner_id: str = "agent",
        attach: bool = False,
        ttl_ms: int | None = None,
        reason: str = "",
        instructions: str = "",
        checklist: list[str] | None = None,
        timeout_ms: int | None = None,
        result_ttl_ms: int | None = None,
        transport: str = "",
    ) -> dict[str, Any]:
        result = await app.tools.dispatch(
            "page_session",
            _clean(
                {
                    "action": action,
                    "session_id": session_id,
                    "profile_id": profile_id,
                    "profile_name": profile_name,
                    "owner_id": owner_id,
                    "attach": attach,
                    "ttl_ms": ttl_ms,
                    "reason": reason,
                    "instructions": instructions,
                    "checklist": checklist,
                    "timeout_ms": timeout_ms,
                    "result_ttl_ms": result_ttl_ms,
                    "transport": transport,
                }
            ),
        )
        return result.to_dict()

    async def page_handoff(
        action: str,
        session_id: str = "",
        handoff_id: str = "",
        reason: str = "manual",
        instructions: str = "",
        checklist: list[str] | None = None,
        timeout_ms: int | None = None,
        result_ttl_ms: int | None = None,
        transport: str = "",
        wait: bool = True,
        attach: bool = False,
    ) -> dict[str, Any]:
        result = await app.tools.dispatch(
            "page_handoff",
            _clean(
                {
                    "action": action,
                    "session_id": session_id,
                    "handoff_id": handoff_id,
                    "reason": reason,
                    "instructions": instructions,
                    "checklist": checklist,
                    "timeout_ms": timeout_ms,
                    "result_ttl_ms": result_ttl_ms,
                    "transport": transport,
                    "wait": wait,
                    "attach": attach,
                }
            ),
        )
        return result.to_dict()

    return {"page_session": page_session, "page_handoff": page_handoff}
