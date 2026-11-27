"""M4 network routes — page_net, page_route, page_ws and page_transport.

Why a separate mixin: the network surface is opt-in
(``PAGEHAND_TOOLSET=network``) and every action has its own strict argument set,
so a field that belongs to another action fails closed before any service call
(T-899). Handlers only normalise shapes; the four application owners
(``NetworkService``/``NetworkExport``, ``RouteService``, ``StreamService``,
``TransportService``) hold the behaviour (ADR 0059/0060).
"""

from __future__ import annotations

from collections.abc import Mapping

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.interfaces.mcp.app_protocol import AppLike
from pagehand.interfaces.mcp.contract import (
    _invalid_action,
    _opt_bool,
    _opt_int,
    _opt_str,
    _reject_unknown,
    _str,
)

_NET_ACTIONS = ["list", "get", "summary", "stats", "clear", "export"]
_NET_ARGS: dict[str, frozenset[str]] = {
    "list": frozenset(
        {"action", "session_id", "filters", "since_seq", "until_seq", "limit", "cursor"}
    ),
    "get": frozenset(
        {"action", "session_id", "request_id", "include_body", "body_limit", "body_offset"}
    ),
    "summary": frozenset({"action", "session_id", "filters", "since_seq", "until_seq"}),
    "stats": frozenset({"action", "session_id"}),
    "clear": frozenset({"action", "session_id", "tab_id", "disk"}),
    "export": frozenset(
        {
            "action",
            "session_id",
            "format",
            "include_bodies",
            "since_seq",
            "until_seq",
            "max_bytes",
            "path",
        }
    ),
}

_ROUTE_ACTIONS = ["add", "list", "remove", "clear"]
_ROUTE_ARGS: dict[str, frozenset[str]] = {
    "add": frozenset({"action", "session_id", "rule", "scope", "persist", "tab_id"}),
    "list": frozenset({"action", "session_id", "scope", "tab_id"}),
    "remove": frozenset({"action", "session_id", "rule_id", "scope", "tab_id"}),
    "clear": frozenset({"action", "session_id", "scope", "tab_id"}),
}

_WS_ACTIONS = ["connections", "frames", "send", "close"]
_WS_ARGS: dict[str, frozenset[str]] = {
    "connections": frozenset({"action", "session_id", "kind", "since_seq"}),
    "frames": frozenset(
        {
            "action",
            "session_id",
            "connection_id",
            "since_seq",
            "limit",
            "include_payload",
            "payload_limit",
            "payload_offset",
        }
    ),
    "send": frozenset({"action", "session_id", "connection_id", "text", "base64", "opcode"}),
    "close": frozenset({"action", "session_id", "connection_id", "code", "reason"}),
}

_TRANSPORT_ACTIONS = [
    "status",
    "set_proxy",
    "clear_proxy",
    "set_client_cert",
    "set_basic_auth",
    "clear_basic_auth",
]
_TRANSPORT_ARGS: dict[str, frozenset[str]] = {
    "status": frozenset({"action", "session_id"}),
    "set_proxy": frozenset({"action", "session_id", "proxy"}),
    "clear_proxy": frozenset({"action", "session_id"}),
    "set_client_cert": frozenset({"action", "session_id", "cert"}),
    "set_basic_auth": frozenset({"action", "session_id", "auth"}),
    "clear_basic_auth": frozenset({"action", "session_id", "origin"}),
}


def _strict(
    tool: str,
    args: Mapping[str, object],
    actions: list[str],
    table: dict[str, frozenset[str]],
) -> str:
    action = _str(args, "action")
    allowed = table.get(action)
    if allowed is None:
        raise _invalid_action(tool, action, actions)
    _reject_unknown(tool, args, allowed)
    return action


def _object(args: Mapping[str, object], key: str) -> Mapping[str, object] | None:
    value = args.get(key)
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            f"{key} must be an object",
            details={"param": key},
        )
    return value


class ToolRoutesNetwork:
    _app: AppLike

    async def _net(self, args: Mapping[str, object]) -> dict[str, object]:
        action = _strict("page_net", args, _NET_ACTIONS, _NET_ARGS)
        session_id = _str(args, "session_id")
        if action == "list":
            return self._app.network.list(
                session_id,
                filters=_object(args, "filters"),
                since_seq=_opt_int(args, "since_seq"),
                until_seq=_opt_int(args, "until_seq"),
                limit=_opt_int(args, "limit"),
                cursor=_opt_str(args, "cursor"),
            )
        if action == "get":
            include = _opt_bool(args, "include_body")
            return self._app.network.get(
                session_id,
                _str(args, "request_id"),
                include_body=True if include is None else include,
                body_limit=_opt_int(args, "body_limit"),
                body_offset=_opt_int(args, "body_offset") or 0,
            )
        if action == "summary":
            return self._app.network.summary(
                session_id,
                filters=_object(args, "filters"),
                since_seq=_opt_int(args, "since_seq"),
                until_seq=_opt_int(args, "until_seq"),
            )
        if action == "stats":
            return self._app.network.stats(session_id)
        if action == "clear":
            return self._app.network.clear(
                session_id,
                tab_id=_opt_str(args, "tab_id"),
                disk=bool(_opt_bool(args, "disk")),
            )
        include_bodies = _opt_bool(args, "include_bodies")
        return self._app.network_export.export(
            session_id,
            format=_opt_str(args, "format") or "har",
            include_bodies=True if include_bodies is None else include_bodies,
            since_seq=_opt_int(args, "since_seq"),
            until_seq=_opt_int(args, "until_seq"),
            max_bytes=_opt_int(args, "max_bytes"),
            path=_opt_str(args, "path"),
        )

    async def _route_rules(self, args: Mapping[str, object]) -> dict[str, object]:
        action = _strict("page_route", args, _ROUTE_ACTIONS, _ROUTE_ARGS)
        session_id = _str(args, "session_id")
        routes = self._app.routes
        if action == "add":
            rule = _object(args, "rule")
            if rule is None:
                raise PageHandError(
                    ErrorCode.TOOL_ACTION_INVALID,
                    "rule is required for add",
                    details={"param": "rule"},
                )
            return await routes.add(
                session_id,
                rule,
                scope=_opt_str(args, "scope"),
                persist=_opt_bool(args, "persist"),
                tab_id=_opt_str(args, "tab_id"),
            )
        if action == "list":
            return await routes.list(
                session_id, scope=_opt_str(args, "scope"), tab_id=_opt_str(args, "tab_id")
            )
        if action == "remove":
            return await routes.remove(
                session_id,
                _str(args, "rule_id"),
                scope=_opt_str(args, "scope"),
                tab_id=_opt_str(args, "tab_id"),
            )
        return await routes.clear(
            session_id,
            scope=_opt_str(args, "scope") or "",
            tab_id=_opt_str(args, "tab_id"),
        )

    async def _ws(self, args: Mapping[str, object]) -> dict[str, object]:
        action = _strict("page_ws", args, _WS_ACTIONS, _WS_ARGS)
        session_id = _str(args, "session_id")
        streams = self._app.streams
        if action == "connections":
            return streams.connections(
                session_id, kind=_opt_str(args, "kind"), since_seq=_opt_int(args, "since_seq")
            )
        if action == "frames":
            include = _opt_bool(args, "include_payload")
            return streams.frames(
                session_id,
                _str(args, "connection_id"),
                since_seq=_opt_int(args, "since_seq") or 0,
                limit=_opt_int(args, "limit"),
                include_payload=True if include is None else include,
                payload_limit=_opt_int(args, "payload_limit"),
                payload_offset=_opt_int(args, "payload_offset") or 0,
            )
        if action == "send":
            raw_text = args.get("text")
            raw_base64 = args.get("base64")
            return await streams.send(
                session_id,
                _str(args, "connection_id"),
                text=raw_text if isinstance(raw_text, str) else None,
                base64_value=raw_base64 if isinstance(raw_base64, str) else None,
                opcode=_opt_str(args, "opcode"),
            )
        code = _opt_int(args, "code")
        return await streams.close(
            session_id,
            _str(args, "connection_id"),
            code=1_000 if code is None else code,
            reason=_opt_str(args, "reason") or "",
        )

    async def _transport(self, args: Mapping[str, object]) -> dict[str, object]:
        action = _strict("page_transport", args, _TRANSPORT_ACTIONS, _TRANSPORT_ARGS)
        session_id = _str(args, "session_id")
        transport = self._app.transport
        if action == "status":
            return transport.status(session_id)
        if action == "clear_proxy":
            return transport.clear_proxy(session_id)
        if action == "set_proxy":
            return transport.set_proxy(session_id, _required_object(args, "proxy"))
        if action == "set_client_cert":
            return transport.set_client_cert(session_id, _required_object(args, "cert"))
        if action == "set_basic_auth":
            return transport.set_basic_auth(session_id, _required_object(args, "auth"))
        return transport.clear_basic_auth(session_id, _str(args, "origin"))


def _required_object(args: Mapping[str, object], key: str) -> Mapping[str, object]:
    value = _object(args, key)
    if value is None:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            f"{key} is required for this action",
            details={"param": key},
        )
    return value
