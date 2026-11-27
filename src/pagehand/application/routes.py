"""Route service — the thin application owner for ``page_route`` rules.

Boundary order: session resolve → scope/persist check → rule validation →
store mutation → metadata-only audit. Scope isolation and id uniqueness belong
to the store; matching, precedence and target policy belong to
``domain.route``. There is no MCP action here and no payload ever reaches the
audit sink (A19/ADR 0060).
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence

from pagehand.application.audit import AuditLog
from pagehand.application.route_egress import RouteTargetGuard
from pagehand.application.route_lifecycle import RouteLifecycleMixin
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.route import (
    RouteBounds,
    RouteRequest,
    RouteRule,
    rank,
    select,
)
from pagehand.domain.route_parse import build_rule
from pagehand.domain.route_validate import validate_rule, validate_scope
from pagehand.domain.secret import normalize_origin
from pagehand.ports.routes import RouteStore

_MAX_TAB_CHARS = 256


class RouteService(RouteLifecycleMixin):
    def __init__(
        self,
        store: RouteStore,
        sessions: SessionRegistry,
        *,
        audit: AuditLog | None = None,
        bounds: RouteBounds | None = None,
        allowed_origins: Sequence[str] = (),
        targets: RouteTargetGuard | None = None,
    ) -> None:
        self._store = store
        self._sessions = sessions
        self._audit = audit
        self._bounds = bounds or RouteBounds()
        self._origins = tuple(normalize_origin(item) for item in allowed_origins)
        self._targets = targets
        # One writer per RouteSet: validation is pure, the check-then-insert is
        # serialized so the cap and the duplicate guarantee hold under gather.
        self._write_lock = asyncio.Lock()

    async def add(
        self,
        session_id: str,
        rule: Mapping[str, object] | RouteRule,
        *,
        scope: str | None = None,
        persist: bool | None = None,
        tab_id: str | None = None,
    ) -> dict[str, object]:
        session = self._sessions.get(session_id)
        target_tab = self._tab(session, tab_id)
        parsed = self._coerce(rule, scope=scope, persist=persist)
        await self._check_target(parsed, session.session_id)
        async with self._write_lock:
            entry = self._store.add(
                parsed,
                session_id=session.session_id,
                tab_id=target_tab,
                profile_id=session.profile_id,
            )
            self._audit_mutation(
                session_id,
                "add",
                target_id=entry.rule.id,
                mode=entry.rule.mode,
                scope=entry.rule.scope,
            )
        payload = entry.rule.to_dict()
        payload["accepted"] = True
        return payload

    async def list(
        self,
        session_id: str,
        *,
        scope: str | None = None,
        tab_id: str | None = None,
    ) -> dict[str, object]:
        session = self._sessions.get(session_id)
        target_tab = self._tab(session, tab_id)
        if scope is not None:
            validate_scope(scope)
        entries = self._store.list(
            session_id=session.session_id,
            tab_id=target_tab,
            profile_id=session.profile_id,
            scope=scope,
        )
        ranked = rank(tuple(entry.rule for entry in entries))
        return {
            "session_id": session.session_id,
            "tab_id": target_tab,
            "scope": scope,
            "rules": [rule.to_dict() for rule in ranked],
        }

    async def remove(
        self,
        session_id: str,
        rule_id: str,
        *,
        scope: str | None = None,
        tab_id: str | None = None,
    ) -> dict[str, object]:
        session = self._sessions.get(session_id)
        target_tab = self._tab(session, tab_id)
        if not isinstance(rule_id, str) or not rule_id:
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "rule_id must be a non-empty string or 'all'",
                details={"param": "rule_id"},
            )
        async with self._write_lock:
            if rule_id == "all":
                removed = await self._remove_all(session, target_tab, scope, session_id)
                return removed
            entry = self._store.remove(
                rule_id,
                session_id=session.session_id,
                tab_id=target_tab,
                profile_id=session.profile_id,
            )
            self._audit_mutation(
                session_id,
                "remove",
                target_id=entry.rule.id,
                mode=entry.rule.mode,
                scope=entry.rule.scope,
            )
        return {"session_id": session.session_id, "rule_id": rule_id, "removed": 1}

    async def _remove_all(
        self,
        session: Session,
        target_tab: str,
        scope: str | None,
        session_id: str,
    ) -> dict[str, object]:
        if scope is None:
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "scope is required when removing every rule",
                details={"param": "scope", "allowed": ["tab", "session", "profile"]},
            )
        validate_scope(scope)
        entries = self._store.remove_all(
            session_id=session.session_id,
            tab_id=target_tab,
            profile_id=session.profile_id,
            scope=scope,
        )
        self._audit_mutation(
            session_id,
            "remove",
            scope=scope,
            count=len(entries),
        )
        return {
            "session_id": session.session_id,
            "scope": scope,
            "removed": len(entries),
        }

    async def clear(
        self,
        session_id: str,
        *,
        scope: str,
        tab_id: str | None = None,
    ) -> dict[str, object]:
        session = self._sessions.get(session_id)
        target_tab = self._tab(session, tab_id)
        validate_scope(scope)
        async with self._write_lock:
            entries = self._store.clear(
                session_id=session.session_id,
                tab_id=target_tab,
                profile_id=session.profile_id,
                scope=scope,
            )
            self._audit_mutation(
                session_id,
                "clear",
                scope=scope,
                count=len(entries),
            )
        return {
            "session_id": session.session_id,
            "scope": scope,
            "cleared": len(entries),
        }

    def select(
        self,
        session_id: str,
        request: RouteRequest,
        *,
        tab_id: str | None = None,
    ) -> dict[str, object]:
        """Resolve the one winning rule; no match is the implicit default allow."""
        session = self._sessions.get(session_id)
        target_tab = self._tab(session, tab_id)
        rule = select(
            self._store.active(
                session_id=session.session_id,
                tab_id=target_tab,
                profile_id=session.profile_id,
            ),
            request,
        )
        if rule is None:
            return {"mode": "allow", "rule_id": None}
        payload = rule.to_dict()
        payload["rule_id"] = rule.id
        return payload

    # -- internals ---------------------------------------------------------

    def _coerce(
        self,
        rule: Mapping[str, object] | RouteRule,
        *,
        scope: str | None,
        persist: bool | None,
    ) -> RouteRule:
        if isinstance(rule, RouteRule):
            if (scope is not None and scope != rule.scope) or (
                persist is not None and persist != rule.persist
            ):
                raise PageHandError(
                    ErrorCode.SCHEMA_INVALID,
                    "scope/persist disagree with the supplied rule",
                    details={"param": "scope"},
                )
            validate_rule(rule, bounds=self._bounds, allowed_origins=self._origins)
            return rule
        return build_rule(
            rule,
            scope=scope,
            persist=persist,
            bounds=self._bounds,
            allowed_origins=self._origins,
        )

    def _tab(self, session: Session, tab_id: str | None) -> str:
        candidate = session.tab_id if tab_id is None else tab_id
        if not isinstance(candidate, str) or not candidate or len(candidate) > _MAX_TAB_CHARS:
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "tab_id must be a bounded non-empty string",
                details={"param": "tab_id", "max": _MAX_TAB_CHARS},
            )
        return candidate


__all__ = ["RouteService"]
