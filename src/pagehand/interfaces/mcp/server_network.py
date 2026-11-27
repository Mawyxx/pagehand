"""M4 network MCP registration — split out of the core server file.

Four handlers, one per ADR 0059 owner. They only forward the caller's
arguments; per-action strictness lives in ``routes_network``.
"""

from __future__ import annotations

from typing import Any

from pagehand.composition import App


def _drop_none(arguments: dict[str, object]) -> dict[str, object]:
    return {key: value for key, value in arguments.items() if value is not None}


def network_tools(app: App) -> dict[str, Any]:
    async def page_net(
        action: str,
        session_id: str = "",
        request_id: str | None = None,
        filters: dict[str, object] | None = None,
        since_seq: int | None = None,
        until_seq: int | None = None,
        limit: int | None = None,
        cursor: str | None = None,
        include_body: bool | None = None,
        body_limit: int | None = None,
        body_offset: int | None = None,
        tab_id: str | None = None,
        disk: bool | None = None,
        format: str | None = None,
        include_bodies: bool | None = None,
        max_bytes: int | None = None,
        path: str | None = None,
    ) -> dict[str, Any]:
        result = await app.tools.dispatch(
            "page_net",
            _drop_none(
                {
                    "action": action,
                    "session_id": session_id,
                    "request_id": request_id,
                    "filters": filters,
                    "since_seq": since_seq,
                    "until_seq": until_seq,
                    "limit": limit,
                    "cursor": cursor,
                    "include_body": include_body,
                    "body_limit": body_limit,
                    "body_offset": body_offset,
                    "tab_id": tab_id,
                    "disk": disk,
                    "format": format,
                    "include_bodies": include_bodies,
                    "max_bytes": max_bytes,
                    "path": path,
                }
            ),
        )
        return result.to_dict()

    async def page_route(
        action: str,
        session_id: str = "",
        rule: dict[str, object] | None = None,
        scope: str | None = None,
        persist: bool | None = None,
        tab_id: str | None = None,
        rule_id: str | None = None,
    ) -> dict[str, Any]:
        result = await app.tools.dispatch(
            "page_route",
            _drop_none(
                {
                    "action": action,
                    "session_id": session_id,
                    "rule": rule,
                    "scope": scope,
                    "persist": persist,
                    "tab_id": tab_id,
                    "rule_id": rule_id,
                }
            ),
        )
        return result.to_dict()

    async def page_ws(
        action: str,
        session_id: str = "",
        connection_id: str | None = None,
        kind: str | None = None,
        since_seq: int | None = None,
        limit: int | None = None,
        include_payload: bool | None = None,
        payload_limit: int | None = None,
        payload_offset: int | None = None,
        text: str | None = None,
        base64: str | None = None,
        opcode: str | None = None,
        code: int | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        result = await app.tools.dispatch(
            "page_ws",
            _drop_none(
                {
                    "action": action,
                    "session_id": session_id,
                    "connection_id": connection_id,
                    "kind": kind,
                    "since_seq": since_seq,
                    "limit": limit,
                    "include_payload": include_payload,
                    "payload_limit": payload_limit,
                    "payload_offset": payload_offset,
                    "text": text,
                    "base64": base64,
                    "opcode": opcode,
                    "code": code,
                    "reason": reason,
                }
            ),
        )
        return result.to_dict()

    async def page_transport(
        action: str,
        session_id: str = "",
        proxy: dict[str, object] | None = None,
        cert: dict[str, object] | None = None,
        auth: dict[str, object] | None = None,
        origin: str | None = None,
    ) -> dict[str, Any]:
        result = await app.tools.dispatch(
            "page_transport",
            _drop_none(
                {
                    "action": action,
                    "session_id": session_id,
                    "proxy": proxy,
                    "cert": cert,
                    "auth": auth,
                    "origin": origin,
                }
            ),
        )
        return result.to_dict()

    return {
        "page_net": page_net,
        "page_route": page_route,
        "page_ws": page_ws,
        "page_transport": page_transport,
    }


def wait_tool(app: App) -> dict[str, Any]:
    """The core wait handler, registered by the server next to the network owners."""

    async def page_wait_for(
        session_id: str,
        condition: str,
        timeout_ms: int = 10_000,
        since_seq: int | None = None,
        method: str = "",
        url: str = "",
        url_regex: str = "",
        status: str = "",
        kind: str = "",
        resource_type: str = "",
        quiet_ms: int | None = None,
        download_id: str = "",
        download_state: list[str] | None = None,
    ) -> dict[str, Any]:
        result = await app.tools.dispatch(
            "page_wait_for",
            _drop_none(
                {
                    "session_id": session_id,
                    "condition": condition,
                    "timeout_ms": timeout_ms,
                    "since_seq": since_seq,
                    "method": method,
                    "url": url,
                    "url_regex": url_regex,
                    "status": status,
                    "kind": kind,
                    "resource_type": resource_type,
                    "quiet_ms": quiet_ms,
                    "download_id": download_id,
                    "download_state": download_state,
                }
            ),
        )
        return result.to_dict()

    return {"page_wait_for": page_wait_for}
