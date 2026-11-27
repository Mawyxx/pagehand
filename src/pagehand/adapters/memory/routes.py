"""In-memory route store — the production RouteSet adapter for the M4 slice.

One dict keeps insertion order, so ranking is a stable sort over it. Ownership
keys (session/tab/profile) implement scope isolation; ids are unique across the
whole store so ``remove(rule_id)`` is never ambiguous. The store is synchronous:
the one writer (``RouteService``) serializes mutations, so a check-then-insert
cannot be interleaved.
"""

from __future__ import annotations

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.route import (
    RouteBounds,
    RouteEntry,
    RouteRule,
)
from pagehand.domain.route_validate import validate_rule, validate_scope


class InMemoryRouteStore:
    def __init__(
        self,
        *,
        bounds: RouteBounds | None = None,
        rule_limit: int | None = None,
    ) -> None:
        self._bounds = bounds or RouteBounds()
        self._limit = self._checked_limit(rule_limit)
        self._entries: dict[str, RouteEntry] = {}

    def _checked_limit(self, rule_limit: int | None) -> int:
        if rule_limit is None:
            return self._bounds.rules_default
        if type(rule_limit) is not int or not 1 <= rule_limit <= self._bounds.rules_cap:
            raise PageHandError(
                ErrorCode.LIMIT_EXCEEDED,
                "rule_limit is out of range",
                details={
                    "param": "rule_limit",
                    "value": rule_limit,
                    "min": 1,
                    "max": self._bounds.rules_cap,
                },
            )
        return rule_limit

    def add(
        self,
        rule: RouteRule,
        *,
        session_id: str,
        tab_id: str,
        profile_id: str,
    ) -> RouteEntry:
        validate_rule(rule, bounds=self._bounds)
        existing = self._entries.get(rule.id)
        if existing is not None:
            raise PageHandError(
                ErrorCode.ROUTE_DUPLICATE,
                "an active rule already uses this id",
                details={"rule_id": rule.id, "scope": existing.rule.scope},
            )
        count = len(
            self._visible(
                rule.scope,
                session_id=session_id,
                tab_id=tab_id,
                profile_id=profile_id,
            )
        )
        if count >= self._limit:
            raise PageHandError(
                ErrorCode.LIMIT_EXCEEDED,
                "route rule cap reached for this scope",
                details={
                    "param": "rules",
                    "scope": rule.scope,
                    "count": count,
                    "max": self._limit,
                },
            )
        entry = RouteEntry(
            rule=rule,
            session_id=session_id,
            tab_id=tab_id,
            profile_id=profile_id,
        )
        self._entries[rule.id] = entry
        return entry

    def list(
        self,
        *,
        session_id: str,
        tab_id: str,
        profile_id: str,
        scope: str | None = None,
    ) -> tuple[RouteEntry, ...]:
        if scope is not None:
            validate_scope(scope)
        return self._visible(
            scope,
            session_id=session_id,
            tab_id=tab_id,
            profile_id=profile_id,
        )

    def active(
        self,
        *,
        session_id: str,
        tab_id: str,
        profile_id: str,
    ) -> tuple[RouteRule, ...]:
        return tuple(
            entry.rule
            for entry in self._visible(
                None,
                session_id=session_id,
                tab_id=tab_id,
                profile_id=profile_id,
            )
        )

    def remove(
        self,
        rule_id: str,
        *,
        session_id: str,
        tab_id: str,
        profile_id: str,
    ) -> RouteEntry:
        entry = self._entries.get(rule_id)
        if entry is None or not entry.applies(
            session_id=session_id,
            tab_id=tab_id,
            profile_id=profile_id,
        ):
            raise PageHandError(
                ErrorCode.ROUTE_NOT_FOUND,
                "no active rule has this id in the current scope",
                details={"rule_id": rule_id},
            )
        del self._entries[rule_id]
        return entry

    def remove_all(
        self,
        *,
        session_id: str,
        tab_id: str,
        profile_id: str,
        scope: str,
    ) -> tuple[RouteEntry, ...]:
        return self.clear(
            session_id=session_id,
            tab_id=tab_id,
            profile_id=profile_id,
            scope=scope,
        )

    def clear(
        self,
        *,
        session_id: str,
        tab_id: str,
        profile_id: str,
        scope: str,
    ) -> tuple[RouteEntry, ...]:
        validate_scope(scope)
        removed = self._visible(
            scope,
            session_id=session_id,
            tab_id=tab_id,
            profile_id=profile_id,
        )
        for entry in removed:
            del self._entries[entry.rule.id]
        return removed

    def release(self, session_id: str) -> tuple[RouteEntry, ...]:
        """Drop every tab/session rule owned by one session; profile rules stay.

        Called from the session-close hook: a closed tab/session must not leave
        interception rules behind, while a persisted profile rule is deliberately
        independent of the session that created it (T-851/T-850).
        """
        removed = tuple(
            entry
            for entry in self._entries.values()
            if entry.session_id == session_id and entry.rule.scope != "profile"
        )
        for entry in removed:
            del self._entries[entry.rule.id]
        return removed

    def _visible(
        self,
        scope: str | None,
        *,
        session_id: str,
        tab_id: str,
        profile_id: str,
    ) -> tuple[RouteEntry, ...]:
        return tuple(
            entry
            for entry in self._entries.values()
            if entry.applies(
                session_id=session_id,
                tab_id=tab_id,
                profile_id=profile_id,
            )
            and (scope is None or entry.rule.scope == scope)
        )


__all__ = ["InMemoryRouteStore"]
