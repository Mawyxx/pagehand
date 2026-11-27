"""Route store port — the write side of the per-scope RouteSet aggregate.

Declarations only. The production in-memory adapter is
``adapters/memory/routes.py``; ``application.routes.RouteService`` owns
validation, persistence and audit around it.
"""

from __future__ import annotations

from typing import Protocol

from pagehand.domain.route import RouteEntry, RouteRequest, RouteRule


class RouteSelector(Protocol):
    """Read side the interceptor consumes; ``RouteService`` is the production owner."""

    def select(
        self,
        session_id: str,
        request: RouteRequest,
        *,
        tab_id: str | None = None,
    ) -> dict[str, object]: ...


class RouteStore(Protocol):
    def add(
        self,
        rule: RouteRule,
        *,
        session_id: str,
        tab_id: str,
        profile_id: str,
    ) -> RouteEntry: ...

    def list(
        self,
        *,
        session_id: str,
        tab_id: str,
        profile_id: str,
        scope: str | None = None,
    ) -> tuple[RouteEntry, ...]: ...

    def active(
        self,
        *,
        session_id: str,
        tab_id: str,
        profile_id: str,
    ) -> tuple[RouteRule, ...]: ...

    def remove(
        self,
        rule_id: str,
        *,
        session_id: str,
        tab_id: str,
        profile_id: str,
    ) -> RouteEntry: ...

    def remove_all(
        self,
        *,
        session_id: str,
        tab_id: str,
        profile_id: str,
        scope: str,
    ) -> tuple[RouteEntry, ...]: ...

    def clear(
        self,
        *,
        session_id: str,
        tab_id: str,
        profile_id: str,
        scope: str,
    ) -> tuple[RouteEntry, ...]: ...

    def release(self, session_id: str) -> tuple[RouteEntry, ...]:
        """Drop tab/session rules for a closed session; keep profile rules."""
        ...


__all__ = ["RouteSelector", "RouteStore"]
