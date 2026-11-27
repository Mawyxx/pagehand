"""Auxiliary MCP views — session lifecycle, health/history and capability map."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from pagehand.application.audit import AuditLog
from pagehand.application.checkpoint import CheckpointService
from pagehand.application.handoff import HandoffCoordinator
from pagehand.application.job import JobService
from pagehand.application.navigation import NavigationSupervisor
from pagehand.application.network import NetworkService
from pagehand.application.profiles import ProfilesService
from pagehand.application.schemas import SchemaRegistry
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.state import StateService
from pagehand.application.state_reload import reload_state
from pagehand.application.task import TaskService
from pagehand.domain.checkpoint import SessionPhase
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.readiness import WaitPolicy
from pagehand.domain.redact import redact_url
from pagehand.interfaces.mcp.contract import (
    TOOL_GROUPS,
    TOOLS,
    _invalid_action,
    _opt_int,
    _opt_str,
    _reject_unknown,
    _str,
    tools_for,
)
from pagehand.ports.clock import Clock


class _MetaApp(Protocol):
    sessions: SessionRegistry
    schemas: SchemaRegistry
    tasks: TaskService
    jobs: JobService
    profiles: ProfilesService
    checkpoints: CheckpointService
    state: StateService | None
    handoff: HandoffCoordinator
    navigation: NavigationSupervisor
    network: NetworkService
    clock: Clock
    toolset: str
    audit: AuditLog


_ACTIONS = [
    "open",
    "close",
    "list",
    "checkpoint",
    "recover",
    "resume",
    "touch",
    "pin",
    "pause",
    "reload_state",
]

_SESSION_ARGS = frozenset(
    {
        "action",
        "session_id",
        "profile_id",
        "profile_name",
        "owner_id",
        "attach",
        "ttl_ms",
        "reason",
        "instructions",
        "checklist",
        "timeout_ms",
        "result_ttl_ms",
        "transport",
    }
)


async def session_action(app: _MetaApp, args: Mapping[str, object]) -> dict[str, object]:
    _reject_unknown("page_session", args, _SESSION_ARGS)
    action = _str(args, "action")
    _require_scoped_ttl(action, args)
    if action == "open":
        session = await app.profiles.open(
            profile_name=_opt_str(args, "profile_name"),
            profile_id=_opt_str(args, "profile_id"),
            owner_id=_opt_str(args, "owner_id") or "agent",
            attach=bool(args.get("attach", False)),
        )
        return {"session": session.info()}
    if action == "close":
        session = app.sessions.peek(_str(args, "session_id"))
        if app.checkpoints.enabled:
            await app.checkpoints.force(session, reason="close", now_ms=app.clock.now_ms())
        closed = await app.sessions.close(session.session_id)
        app.schemas.clear(closed)
        app.tasks.purge_session(closed.session_id)
        await app.jobs.purge_session(closed.session_id)
        return {"session": closed.info()}
    if action == "list":
        return {"sessions": app.sessions.list()}
    if action == "checkpoint":
        return await _checkpoint(app, args)
    if action == "recover":
        return _recover(app, args)
    if action == "resume":
        return await _resume(app, args)
    if action == "touch":
        return {"session": app.sessions.get(_str(args, "session_id"), allow_paused=True).info()}
    tail = await _later_actions(app, action, args)
    if tail is not None:
        return tail
    raise _invalid_action("page_session", action, _ACTIONS)


async def _later_actions(
    app: _MetaApp, action: str, args: Mapping[str, object]
) -> dict[str, object] | None:
    if action == "pin":
        return _pin(app, args)
    if action == "reload_state":
        return await _reload_state(app, args)
    if action == "pause":
        return await app.handoff.request(
            session_id=_str(args, "session_id"),
            reason=_opt_str(args, "reason") or "auth",
            instructions=_opt_str(args, "instructions"),
            checklist=args.get("checklist"),
            timeout_ms=_opt_int(args, "timeout_ms"),
            result_ttl_ms=_opt_int(args, "result_ttl_ms"),
            transport=_opt_str(args, "transport"),
            wait=False,
            attach=bool(args.get("attach", False)),
        )
    return None


def _require_scoped_ttl(action: str, args: Mapping[str, object]) -> None:
    """ttl_ms is pin-only; silently ignoring it on open is a contract lie."""
    if args.get("ttl_ms") is not None and action != "pin":
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "ttl_ms is scoped to the pin action",
            details={"param": "ttl_ms", "action": action, "scoped_to": ["pin"]},
        )


async def _checkpoint(app: _MetaApp, args: Mapping[str, object]) -> dict[str, object]:
    session = app.sessions.get(_str(args, "session_id"), allow_paused=True)
    checkpoint = await app.checkpoints.force(session, reason="manual", now_ms=app.clock.now_ms())
    return {
        "checkpoint_seq": checkpoint.seq,
        "bytes": checkpoint.bytes,
        "at": checkpoint.at_ms,
        "consistent": checkpoint.consistent,
        "last_url": redact_url(checkpoint.last_url),
        "session": session.info(),
    }


def _recover(app: _MetaApp, args: Mapping[str, object]) -> dict[str, object]:
    profile_id = _opt_str(args, "profile_id")
    if profile_id is None:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "profile_id is required to recover a checkpoint",
            details={"param": "profile_id"},
        )
    recovery = app.checkpoints.recover(profile_id, now_ms=app.clock.now_ms())
    if recovery is None:
        return {"recovered": False, "checkpoint_seq": 0, "warnings": ["no checkpoint"]}
    return recovery.payload()


async def _resume(app: _MetaApp, args: Mapping[str, object]) -> dict[str, object]:
    session = app.sessions.peek(_str(args, "session_id"))
    if session.phase() is SessionPhase.PAUSED:
        resumed = app.sessions.unpause(session.session_id, now_ms=app.clock.now_ms())
        return {
            "resumed": True,
            "checkpoint_seq": resumed.checkpoint_seq,
            "session": resumed.info(),
        }
    recovery = await app.checkpoints.resume(
        app.sessions, session.session_id, now_ms=app.clock.now_ms()
    )
    payload: dict[str, object] = {}
    if recovery is not None:
        session.hydrated = True
        last_url = recovery.checkpoint.last_url
        if last_url.startswith(("http://", "https://")):
            await app.navigation.goto(session, last_url, WaitPolicy.auto())
            await app.navigation.ensure_ready(session)
        payload["recovered"] = True
        payload["checkpoint_seq"] = recovery.checkpoint.seq
        payload["warnings"] = [recovery.warning]
    payload["session"] = session.info()
    return payload


def _pin(app: _MetaApp, args: Mapping[str, object]) -> dict[str, object]:
    ttl = _opt_int(args, "ttl_ms")
    default = app.checkpoints.policy.pin_ms
    session: Session = app.sessions.pin(
        _str(args, "session_id"),
        default if ttl is None else ttl,
        now_ms=app.clock.now_ms(),
    )
    return {"session": session.info()}


async def _reload_state(app: _MetaApp, args: Mapping[str, object]) -> dict[str, object]:
    session = app.sessions.get(_str(args, "session_id"))
    if app.sessions.is_busy(session):
        raise PageHandError(
            ErrorCode.SESSION_BUSY,
            "session has an action or task in flight; reload after it settles",
            details={"session_id": session.session_id, "in_flight": session.in_flight},
        )
    return await reload_state(
        app.state,
        session,
        now_ms=app.clock.now_ms(),
        navigate=True,
    )


def meta_payload(app: _MetaApp, args: Mapping[str, object]) -> dict[str, object]:
    mode = _opt_str(args, "mode") or "health"
    if mode == "health":
        return {
            "sessions": app.sessions.list(),
            "degraded": False,
            "network": app.network.health(),
        }
    if mode == "history":
        return {"history": app.audit.tail()}
    raise _invalid_action("page_meta", mode, ["health", "history"])


def capabilities_payload(app: _MetaApp) -> dict[str, object]:
    enabled = tools_for(app.toolset)
    return {
        "toolset": app.toolset,
        "tools": sorted(enabled),
        "groups": {
            name: sorted(tool for tool in tools if tool in enabled)
            for name, tools in TOOL_GROUPS.items()
            if any(tool in enabled for tool in tools)
        },
        "profiles": {
            "core": 16,
            "state": 19,
            "network": 23,
            "capture": 24,
            "capture_target": 26,
            "full": 30,
            "full_implemented": 24,
            "state_status": "IMPLEMENTED",
            "network_status": "IMPLEMENTED",
            "capture_status": "PARTIAL",
            "full_status": "INVESTIGATE",
        },
        "help": "pagehand://help/{tool}/{action}",
    }


__all__ = ["capabilities_payload", "meta_payload", "session_action", "TOOLS"]
