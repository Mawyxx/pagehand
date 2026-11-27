"""Route lifecycle — session release, add-time redirect DNS and the audit edge.

Why a mixin: ``RouteService`` owns the rule API (add/list/remove/clear/select) and
must stay inside the A11 file-size limit. Release and redirect-target checks are a
separate cohesive concern: they run at the session boundary and before a rule is
stored, not on every list/match call.
"""

from __future__ import annotations

from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.application.route_egress import RouteTargetGuard
from pagehand.domain.errors import PageHandError
from pagehand.domain.route import RouteRule
from pagehand.domain.transport import origin_label
from pagehand.ports.routes import RouteStore


class RouteLifecycleMixin:
    _store: RouteStore
    _audit: AuditLog | None
    _targets: RouteTargetGuard | None

    def release_session(self, session_id: str) -> None:
        """Session-close hook: drop tab/session rules, preserve persisted profile rules.

        The hook is synchronous and idempotent; profile scope is the only scope
        that survives the session that created it (T-850/T-851).
        """
        removed = self._store.release(session_id)
        if not removed:
            return
        self._audit_mutation(session_id, "release", count=len(removed), scope="session")

    async def _check_target(self, rule: RouteRule, session_id: str) -> None:
        """Resolve an absolute redirect target before the rule is stored (T-895)."""
        if self._targets is None or rule.mode != "redirect" or rule.to is None:
            return
        if rule.to.startswith("/"):
            return
        try:
            await self._targets.check(rule.to, current_url=None, action="route_add")
        except PageHandError as failure:
            self._audit_mutation(
                session_id,
                "egress_block",
                target_id=origin_label(rule.to),
                mode=failure.code.value,
                scope="redirect",
                result="blocked",
            )
            raise

    def _audit_mutation(
        self,
        session_id: str,
        action: str,
        *,
        target_id: str | None = None,
        mode: str | None = None,
        scope: str | None = None,
        count: int | None = None,
        result: str = "ok",
    ) -> None:
        if self._audit is None:
            return
        self._audit.record(
            AuditRecord(
                seq=0,
                tool="page_route",
                action=action,
                session_id=session_id,
                element_id=None,
                snapshot_id=None,
                duration_ms=0,
                result=result,
                target_id=target_id,
                count=count,
                mode=mode,
                scope=scope,
            )
        )


__all__ = ["RouteLifecycleMixin"]
