"""Capture MCP handler — the flat ``page_capture`` signature (ADR 0072).

Why a sibling module: the server file stays under the size law and capture is an
opt-in profile. The handler only flattens transport arguments; the frozen
per-action argument table and the one application owner live in
``routes_capture``/``application/downloads`` (K2/A11).
"""

from __future__ import annotations

from typing import Any

from pagehand.composition import App
from pagehand.interfaces.mcp.contract import _clean


def capture_tools(app: App) -> dict[str, Any]:
    async def page_capture(
        action: str,
        session_id: str,
        state: list[str] | str | None = None,
        since_seq: int | None = None,
        limit: int | None = None,
        cursor: str = "",
        download_id: str = "",
        name: str = "",
        overwrite: bool = False,
        all: bool = False,
    ) -> dict[str, Any]:
        # Only the selected action's fields may reach the strict table; a default
        # False/"" for another action is not a valid argument (T-1001).
        payload: dict[str, object] = {"action": action, "session_id": session_id}
        if action == "downloads":
            if state is not None:
                payload["state"] = state
            if since_seq is not None:
                payload["since_seq"] = since_seq
            if limit is not None:
                payload["limit"] = limit
            if cursor:
                payload["cursor"] = cursor
        elif action == "download_save":
            if download_id:
                payload["download_id"] = download_id
            if name:
                payload["name"] = name
            if overwrite:
                payload["overwrite"] = True
        elif action == "download_delete":
            if download_id:
                payload["download_id"] = download_id
            if all:
                payload["all"] = True
        result = await app.tools.dispatch("page_capture", _clean(payload))
        return result.to_dict()

    return {"page_capture": page_capture}


__all__ = ["capture_tools"]
