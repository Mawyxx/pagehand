"""MCP tool router — strict dispatch, one envelope, toolset cut, no page logic."""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

from pagehand.application.audit import AuditRecord
from pagehand.application.auth import enforce_tool_gate
from pagehand.application.envelope import clean_envelope, clean_error
from pagehand.application.runtime import RuntimeAspect
from pagehand.config import Autonomy
from pagehand.domain.errors import ErrorCode, PageHandError, error_envelope, map_exception
from pagehand.interfaces.mcp.app_protocol import AppLike
from pagehand.interfaces.mcp.contract import (
    COMPLETE_VALUE_TOOLS,
    TOOLS,
    ToolResult,
    _action,
    _add_page_context,
    _opt_str,
    _session_id,
    _snapshot_id,
    tool_group,
    tools_for,
)
from pagehand.interfaces.mcp.hints import apply_hint
from pagehand.interfaces.mcp.routes import ToolRoutes
from pagehand.interfaces.mcp.routes_capture import ToolRoutesCapture
from pagehand.interfaces.mcp.routes_network import ToolRoutesNetwork
from pagehand.interfaces.mcp.routes_profile import ToolRoutesProfile
from pagehand.interfaces.mcp.routes_state import ToolRoutesState

# One hint per opt-in group: the toolset that actually exposes it (T-1003).
_DISABLED_HINTS = {
    "state": "set PAGEHAND_TOOLSET=state to expose state tools",
    "network": "set PAGEHAND_TOOLSET=network to expose network tools",
    "capture": "set PAGEHAND_TOOLSET=capture to expose capture tools",
}


def _disabled_hint(group: str) -> str:
    """The enabling profile for the group; unknown groups keep the old text."""
    return _DISABLED_HINTS.get(group, f"set PAGEHAND_TOOLSET=state to expose {group} tools")


class ToolRouter(
    ToolRoutes,
    ToolRoutesProfile,
    ToolRoutesState,
    ToolRoutesNetwork,
    ToolRoutesCapture,
):
    def __init__(self, app: AppLike) -> None:
        self._app = app
        self._runtime = RuntimeAspect(app.sessions, app.leases, app.checkpoints, app.clock)

    async def dispatch(self, name: str, arguments: Mapping[str, object]) -> ToolResult:
        started = self._app.clock.monotonic_ms()
        data: dict[str, object] | None = None
        error_code = "ok"
        try:
            data = await self._runtime.around(name, arguments, lambda: self._route(name, arguments))
            # ADR 0060: the network owners and the capture owner already return the
            # complete view (headers, bodies, frame payloads, download paths/URLs).
            # URL-query masking here would replace live values with "***" and lie.
            result = ToolResult(
                ok=True,
                data=data if name in COMPLETE_VALUE_TOOLS else clean_envelope(data),
            )
        except PageHandError as exc:
            enriched = apply_hint(exc)
            error_code = enriched.code.value
            result = ToolResult(
                ok=False,
                error=clean_error(cast(dict[str, object], error_envelope(enriched)["error"])),
            )
        except Exception as exc:  # adapter boundary; mapped once
            mapped = apply_hint(map_exception(exc))
            error_code = mapped.code.value
            result = ToolResult(
                ok=False,
                error=clean_error(cast(dict[str, object], error_envelope(mapped)["error"])),
            )
        duration = self._app.clock.monotonic_ms() - started
        # Meta is derived from the SAME cleaned payload the wire carries: a raw
        # `data` here would re-introduce the URL tokens the envelope removed (T-401).
        clean = result.data
        session_id = _session_id(arguments, clean)
        snapshot_id = _snapshot_id(clean)
        trace_seq = 0
        if session_id is not None:
            try:
                trace_seq = self._app.sessions.get(session_id).trace.seq
            except PageHandError:
                trace_seq = 0
        audit = self._app.audit.record(
            AuditRecord(
                seq=0,
                tool=name,
                action=_action(arguments),
                session_id=session_id,
                element_id=_opt_str(arguments, "element_id"),
                snapshot_id=snapshot_id,
                duration_ms=duration,
                result=error_code,
            )
        )
        meta: dict[str, object] = {
            "duration_ms": duration,
            "untrusted": True,
            "audit_seq": audit.seq,
            "trace_seq": trace_seq,
        }
        _add_page_context(meta, clean)
        if session_id is not None:
            meta["session_id"] = session_id
        if snapshot_id is not None:
            meta["snapshot_id"] = snapshot_id
        return ToolResult(ok=result.ok, data=result.data, error=result.error, meta=meta)

    async def _route(self, name: str, args: Mapping[str, object]) -> dict[str, object]:
        enabled = tools_for(self._app.toolset)
        if name not in enabled:
            group = tool_group(name)
            raise PageHandError(
                ErrorCode.TOOL_DISABLED,
                "tool is not enabled for this toolset",
                details={
                    "tool": name,
                    "group": group,
                    "toolset": self._app.toolset,
                    "hint": _disabled_hint(group),
                },
            )
        await enforce_tool_gate(
            name,
            args,
            sessions=self._app.sessions,
            snapshots=self._app.snapshots,
            autonomy=Autonomy(self._app.autonomy),
        )
        routes = {
            "page_session": self._session,
            "page_nav": self._nav,
            "page_read": self._read,
            "page_act": self._act,
            "page_invoke": self._invoke,
            "page_wait_for": self._wait,
            "page_extract": self._extract,
            "page_task": self._task,
            "page_foreach": self._foreach,
            "page_collect": self._collect,
            "page_job": self._job,
            "page_reconcile": self._reconcile,
            "page_tabs": self._tabs,
            "page_handoff": self._handoff,
            "page_meta": self._meta,
            "page_capabilities": self._capabilities,
            "page_profile": self._profile,
            "page_storage": self._storage,
            "page_secret": self._secret,
            "page_net": self._net,
            "page_route": self._route_rules,
            "page_ws": self._ws,
            "page_transport": self._transport,
            "page_capture": self._capture,
        }
        return await routes[name](args)


__all__ = ["TOOLS", "ToolRouter"]
