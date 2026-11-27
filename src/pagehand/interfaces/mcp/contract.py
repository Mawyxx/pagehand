"""MCP tool contract types and argument helpers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.interfaces.mcp.contract_capture import (
    CAPTURE_TOOL_DOCS as CAPTURE_TOOL_DOCS,
)
from pagehand.interfaces.mcp.contract_capture import CAPTURE_TOOLS as CAPTURE_TOOLS
from pagehand.interfaces.mcp.contract_network import (
    NETWORK_TOOL_DOCS as NETWORK_TOOL_DOCS,
)
from pagehand.interfaces.mcp.contract_network import NETWORK_TOOLS as NETWORK_TOOLS
from pagehand.interfaces.mcp.contract_toolsets import (
    CORE_TOOLS as CORE_TOOLS,
)
from pagehand.interfaces.mcp.contract_toolsets import (
    STATE_TOOLS as STATE_TOOLS,
)
from pagehand.interfaces.mcp.contract_toolsets import (
    TOOLSET_TOOLS as TOOLSET_TOOLS,
)
from pagehand.interfaces.mcp.contract_toolsets import tools_for as tools_for

# ADR 0060: these results carry complete agent-visible values (URLs, paths,
# headers). `page_capture` joins the network owners: a saved jail path and the
# download URL must reach the agent verbatim, never query-masked. The router reads
# this one set instead of hardcoding a tool name (D4 wires the route).
COMPLETE_VALUE_TOOLS = NETWORK_TOOLS | frozenset({"page_capture"})


@dataclass(frozen=True, slots=True)
class ToolResult:
    ok: bool
    data: dict[str, object] | None = None
    error: dict[str, object] | None = None
    meta: dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {"ok": self.ok, "meta": self.meta}
        if self.data is not None:
            payload["data"] = self.data
        if self.error is not None:
            payload["error"] = self.error
        return payload


TOOL_GROUPS = {
    "lifecycle": ("page_session", "page_tabs", "page_handoff"),
    "navigation": ("page_nav", "page_wait_for"),
    "read": ("page_read", "page_meta", "page_capabilities"),
    "act": ("page_act", "page_invoke"),
    "extract": ("page_extract", "page_collect"),
    "task": ("page_task", "page_foreach", "page_job", "page_reconcile"),
    "state": ("page_profile", "page_storage", "page_secret"),
    "network": ("page_net", "page_route", "page_ws", "page_transport"),
    "capture": ("page_capture",),
}

# Only `core`, `state`, `network` and the downloads slice of `capture` are
# implemented (ADR 0059/0072). `full` exposes the 24 that exist today and must
# never claim the 30 target as green (T-898/T-1057); trace/scenario stay 23.


def tool_group(name: str) -> str:
    for group, tools in TOOL_GROUPS.items():
        if name in tools:
            return group
    return "unknown"


TOOLS = {
    "page_session": (
        "open/close/list/checkpoint/recover/resume/touch/pin/pause/reload_state; "
        'Example: {"action":"open","profile_id":"default"}'
    ),
    "page_nav": (
        "goto/back/forward/reload. "
        'Example: {"action":"goto","session_id":"s_1","url":"https://example.com"}'
    ),
    "page_read": (
        "observe/snapshot/text/outline/ax/find/form/catalog/diff/watch/events/unwatch. "
        'Example: {"mode":"observe","session_id":"s_1","max_elements":50}'
    ),
    "page_act": (
        "batch typed actions with observe=auto|compact|snapshot|none. "
        'Example: {"session_id":"s_1","actions":['
        '{"type":"fill","element_id":"el_email","value":"a@b.c"},'
        '{"type":"select","element_id":"el_plan","value":"pro"},'
        '{"type":"check","element_id":"el_terms"},'
        '{"type":"press","key":"Tab"},'
        '{"type":"scroll","delta_y":600},'
        '{"type":"click","element_id":"el_save"}],"observe":"auto"}'
    ),
    "page_invoke": (
        "semantic form/link invoke. "
        'Example: {"session_id":"s_1","element_id":"el_signin","observe":"auto"}'
    ),
    "page_wait_for": (
        "server-side wait: selector/text/url/network_idle/response/mutation/ready/ms/download. "
        "response waits for the next matching response after since_seq (default: now); "
        "download accepts download_id/download_state/since_seq. "
        'Example: {"session_id":"s_1","condition":"download","timeout_ms":10000}'
    ),
    "page_extract": (
        "schema-driven typed extraction; action=run|save|get|list|delete. "
        'Example: {"action":"run","session_id":"s_1","schema":{"kind":"table",'
        '"root":"table#prices","row":"tbody tr",'
        '"fields":[{"name":"title","selector":"td:nth-child(1)"}]}}'
    ),
    "page_task": (
        "task manifest/ledger; every action is session-scoped. "
        'Example: {"action":"start","goal":"collect 50 prices",'
        '"session_id":"s_1"}'
    ),
    "page_foreach": (
        "server-side loop. "
        'Example: {"session_id":"s_1","task_id":"task_1","items":[{"id":"1"}],'
        '"step":{"type":"click","element_id":"el_1"}}'
    ),
    "page_collect": (
        "paginated collection. "
        'Example: {"session_id":"s_1","schema":{"kind":"list","root":"ul#items",'
        '"row":"li","fields":[{"name":"title","selector":"a"}]},"max_items":50}'
    ),
    "page_job": (
        "async job registry; every action is session-scoped. "
        'Example: {"action":"start","kind":"noop","session_id":"s_1","params":{}}'
    ),
    "page_reconcile": (
        'outcome of an ACTION_OUTCOME_UNKNOWN dispatch; Example: {"dispatch_id":"d_1"}'
    ),
    "page_tabs": ('list/open/switch/close/recover. Example: {"action":"list","session_id":"s_1"}'),
    "page_handoff": (
        "human handoff: request/attach/status/cancel/events. "
        'Example: {"action":"request","session_id":"s_1","reason":"login"}'
    ),
    "page_profile": (
        "profile lifecycle: ensure/get/list/archive/delete/clone/export/import/rotate_key/rotate_auth. "
        'Example: {"action":"ensure","name":"work"}'
    ),
    "page_storage": (
        "cookies, localStorage/sessionStorage, IndexedDB, caches, state export/import/prune. "
        'Example: {"action":"cookie_list","session_id":"s_1"}'
    ),
    "page_secret": (
        "one-shot secret handles: add/fill/status/revoke; origin and field bound. "
        'Example: {"action":"add","source":"env","name":"SITE_PASSWORD",'
        '"allowed_origins":["https://app.example"]}'
    ),
    **NETWORK_TOOL_DOCS,
    **CAPTURE_TOOL_DOCS,
    "page_meta": ('console/errors/history/timeline/metrics/health. Example: {"mode":"health"}'),
    "page_capabilities": ("start here: enabled tools, profiles, groups and help. Example: {}"),
}


def _str(args: Mapping[str, object], key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            f"missing required string: {key}",
            details={"param": key},
        )
    return value


def _opt_str(args: Mapping[str, object], key: str) -> str | None:
    value = args.get(key)
    return value if isinstance(value, str) and value else None


def _opt_int(args: Mapping[str, object], key: str) -> int | None:
    value = args.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            f"{key} must be an integer",
            details={"param": key},
        )
    return value


def _opt_bool(args: Mapping[str, object], key: str) -> bool | None:
    value = args.get(key)
    if value is None:
        return None
    if not isinstance(value, bool):
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            f"{key} must be a boolean",
            details={"param": key},
        )
    return value


def _invalid_action(tool: str, action: str, allowed: list[str]) -> PageHandError:
    return PageHandError(
        ErrorCode.TOOL_ACTION_INVALID,
        "unknown action/mode",
        details={"tool": tool, "param": "action", "action": action, "allowed": allowed},
    )


def _reject_unknown(
    tool: str, args: Mapping[str, object], allowed: frozenset[str] | set[str]
) -> None:
    unknown = sorted(str(key) for key in args if key not in allowed)
    if unknown:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "unknown argument",
            details={
                "tool": tool,
                "param": unknown[0],
                "unknown": unknown,
                "allowed": sorted(allowed),
            },
        )


def _clean(arguments: dict[str, object]) -> dict[str, object]:
    return {key: value for key, value in arguments.items() if value not in (None, "")}


def _action(args: Mapping[str, object]) -> str:
    value = args.get("action") or args.get("mode")
    return str(value) if isinstance(value, str) and value else "-"


def _session_id(arguments: Mapping[str, object], data: dict[str, object] | None) -> str | None:
    direct = _opt_str(arguments, "session_id")
    if direct is not None:
        return direct
    if data is None:
        return None
    session = data.get("session")
    if isinstance(session, dict):
        value = session.get("session_id")
        return value if isinstance(value, str) else None
    return None


def _snapshot_id(data: dict[str, object] | None) -> str | None:
    if data is None:
        return None
    direct = data.get("snapshot_id")
    if isinstance(direct, str):
        return direct
    page = data.get("page")
    if isinstance(page, dict):
        value = page.get("snapshot_id")
        return value if isinstance(value, str) else None
    return None


def _add_page_context(meta: dict[str, object], data: dict[str, object] | None) -> None:
    if data is None:
        return
    page = data.get("page")
    if isinstance(page, dict):
        meta["url"] = page.get("url")
        meta["final_url"] = page.get("final_url")
        meta["http_status"] = page.get("http_status")
        meta["ready_state"] = page.get("ready_state")
        meta["navigation"] = page.get("navigation")
        return
    navigation = data.get("navigation")
    if isinstance(navigation, dict):
        meta["navigation"] = navigation
        meta["url"] = navigation.get("to_url")
        meta["final_url"] = navigation.get("to_url")
        meta["http_status"] = navigation.get("status")
        meta["ready_state"] = navigation.get("ready_state")
