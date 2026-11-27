"""Core MCP routes — thin transport over application owners.

Why a mixin: `ToolRouter` keeps dispatch and the toolset cut; the 16 core handlers
are a cohesive transport concern. No handler touches an adapter or a page.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.readiness import WaitPolicy
from pagehand.interfaces.mcp.app_protocol import AppLike
from pagehand.interfaces.mcp.aux_tools import (
    capabilities_payload,
    meta_payload,
    session_action,
)
from pagehand.interfaces.mcp.contract import (
    _invalid_action,
    _opt_int,
    _opt_str,
    _reject_unknown,
    _str,
)
from pagehand.interfaces.mcp.extract_tool import route_extract
from pagehand.interfaces.mcp.payloads import nav_payload

_NAV_ARGS = frozenset({"action", "session_id", "url"})
_READ_ARGS = frozenset(
    {
        "mode",
        "session_id",
        "since_revision",
        "delta",
        "cursor",
        "max_chars",
        "max_elements",
        "include_hidden",
        "query",
        "max_depth",
        "max_nodes",
        "limit",
    }
)
_ACT_ARGS = frozenset(
    {"session_id", "actions", "continue_on_error", "stop_on_navigation", "observe"}
)
_WAIT_ARGS = frozenset(
    {
        "session_id",
        "condition",
        "timeout_ms",
        "since_seq",
        "method",
        "url",
        "url_regex",
        "status",
        "kind",
        "resource_type",
        "quiet_ms",
        "download_id",
        "download_state",
    }
)
_TABS_ARGS = frozenset({"action", "session_id", "tab_id"})
_JOB_ARGS = frozenset({"action", "session_id", "job_id", "kind", "params"})
_TASK_ARGS = frozenset(
    {"action", "session_id", "goal", "task_id", "text", "items", "step", "retry_failed"}
)
_META_ARGS = frozenset({"mode"})


def _wait_filters(args: Mapping[str, object], condition: str) -> dict[str, object] | None:
    """Only the vocabulary of the selected condition; unknown keys never reach it."""
    mapping: tuple[tuple[str, str], ...]
    if condition == "download":
        mapping = (("download_id", "download_id"), ("download_state", "download_state"))
        filters = {target: args[key] for key, target in mapping if args.get(key) not in (None, "")}
        return filters or None
    mapping = (
        ("method", "method"),
        ("url", "url_glob"),
        ("url_regex", "url_regex"),
        ("status", "status"),
        ("kind", "kind"),
        ("resource_type", "resource_type"),
    )
    filters = {target: args[key] for key, target in mapping if args.get(key) is not None}
    return filters or None


_CAPABILITIES_ARGS: frozenset[str] = frozenset()


class ToolRoutes:
    _app: AppLike

    async def _session(self, args: Mapping[str, object]) -> dict[str, object]:
        return await session_action(self._app, args)

    async def _nav(self, args: Mapping[str, object]) -> dict[str, object]:
        _reject_unknown("page_nav", args, _NAV_ARGS)
        action = _str(args, "action")
        session = self._app.sessions.get(_str(args, "session_id"))
        policy = WaitPolicy.auto()
        if action == "goto":
            navigation = await self._app.navigation.goto(session, _str(args, "url"), policy)
        elif action == "reload":
            navigation = await self._app.navigation.reload(session, policy)
        elif action == "back":
            navigation = await self._app.navigation.back(session, policy)
        elif action == "forward":
            navigation = await self._app.navigation.forward(session, policy)
        else:
            raise _invalid_action("page_nav", action, ["goto", "back", "forward", "reload"])
        await self._app.navigation.ensure_ready(session)
        page = await self._app.snapshots.observe(session, refresh=True)
        return nav_payload(navigation, page)

    async def _read(self, args: Mapping[str, object]) -> dict[str, object]:
        _reject_unknown("page_read", args, _READ_ARGS)
        session = self._app.sessions.get(_str(args, "session_id"))
        await self._app.navigation.ensure_ready(session)
        return await self._app.reads.read(session, args)

    async def _act(self, args: Mapping[str, object]) -> dict[str, object]:
        _reject_unknown("page_act", args, _ACT_ARGS)
        session = self._app.sessions.get(_str(args, "session_id"))
        actions = args.get("actions")
        if not isinstance(actions, list) or not actions:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "actions must be a non-empty array",
                details={"param": "actions"},
            )
        return await self._app.actions.act(
            session,
            [cast(dict[str, object], action) for action in actions],
            continue_on_error=bool(args.get("continue_on_error", False)),
            stop_on_navigation=bool(args.get("stop_on_navigation", True)),
            observe=_opt_str(args, "observe") or "auto",
        )

    async def _invoke(self, args: Mapping[str, object]) -> dict[str, object]:
        session = self._app.sessions.get(_str(args, "session_id"))
        return await self._app.actions.invoke(session, dict(args))

    async def _wait(self, args: Mapping[str, object]) -> dict[str, object]:
        _reject_unknown("page_wait_for", args, _WAIT_ARGS)
        session = self._app.sessions.get(_str(args, "session_id"))
        timeout = _opt_int(args, "timeout_ms")
        condition = _str(args, "condition")
        return await self._app.waits.wait(
            session,
            condition,
            10_000 if timeout is None else timeout,
            filters=_wait_filters(args, condition),
            since_seq=_opt_int(args, "since_seq"),
            quiet_ms=_opt_int(args, "quiet_ms"),
        )

    async def _extract(self, args: Mapping[str, object]) -> dict[str, object]:
        return await route_extract(self._app.sessions, self._app.extracts, self._app.schemas, args)

    async def _task(self, args: Mapping[str, object]) -> dict[str, object]:
        _reject_unknown("page_task", args, _TASK_ARGS)
        payload = dict(args)
        session_id = _opt_str(args, "session_id")
        if session_id is not None:
            payload["session"] = self._app.sessions.get(session_id)
        return await self._app.tasks.handle(_str(args, "action"), payload)

    async def _foreach(self, args: Mapping[str, object]) -> dict[str, object]:
        session = self._app.sessions.get(_str(args, "session_id"))
        items = args.get("items")
        if not isinstance(items, list):
            raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "items must be an array")
        step = args.get("step")
        return await self._app.tasks.foreach(
            session,
            _str(args, "task_id"),
            items,
            step if isinstance(step, dict) else None,
            stop_on_error=bool(args.get("stop_on_error", False)),
            retry_failed=bool(args.get("retry_failed", False)),
            template=_opt_str(args, "idempotency_key"),
        )

    async def _collect(self, args: Mapping[str, object]) -> dict[str, object]:
        session = self._app.sessions.get(_str(args, "session_id"))
        schema = args.get("schema")
        schema_name = _opt_str(args, "schema_name")
        if not isinstance(schema, dict) and schema_name is None:
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "schema or schema_name is required",
            )
        dedupe = args.get("dedupe_by")
        dedupe_by = [str(item) for item in dedupe] if isinstance(dedupe, list) else []
        return await self._app.collects.collect(
            session,
            schema if isinstance(schema, dict) else None,
            schema_name=schema_name,
            next_spec=args.get("next"),
            max_pages=_opt_int(args, "max_pages"),
            max_items=_opt_int(args, "max_items"),
            dedupe_by=dedupe_by,
            task_id=_opt_str(args, "task_id"),
        )

    async def _job(self, args: Mapping[str, object]) -> dict[str, object]:
        _reject_unknown("page_job", args, _JOB_ARGS)
        session_id = _opt_str(args, "session_id")
        if session_id is not None:
            self._app.sessions.get(session_id)
        return await self._app.jobs.handle(_str(args, "action"), dict(args))

    async def _reconcile(self, args: Mapping[str, object]) -> dict[str, object]:
        session_id = _str(args, "session_id")
        self._app.sessions.get(session_id)
        return self._app.reconcile.handle(_str(args, "dispatch_id"), session_id)

    async def _tabs(self, args: Mapping[str, object]) -> dict[str, object]:
        _reject_unknown("page_tabs", args, _TABS_ARGS)
        session = self._app.sessions.get(_str(args, "session_id"))
        return self._app.tabs.handle(_str(args, "action"), session, dict(args))

    async def _handoff(self, args: Mapping[str, object]) -> dict[str, object]:
        return await self._app.handoff.handle(_str(args, "action"), dict(args))

    async def _meta(self, args: Mapping[str, object]) -> dict[str, object]:
        _reject_unknown("page_meta", args, _META_ARGS)
        return meta_payload(self._app, args)

    async def _capabilities(self, args: Mapping[str, object]) -> dict[str, object]:
        _reject_unknown("page_capabilities", args, _CAPABILITIES_ARGS)
        return capabilities_payload(self._app)
