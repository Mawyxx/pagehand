"""Transport service — the thin application owner for ``page_transport``.

Boundary order: session/profile resolve → pure validation/bounds → provider
write → metadata-only audit. Observations (429, proxy failure, robots) are
read-only decisions: reads may retry inside one budget, writes never do, a
proxy failure fails closed unless ``fallback_direct`` was explicit, and robots
is opt-in. Proxy/Basic-auth values are returned in full to the agent (ADR 0060);
audit and logs never receive a secret value, and key material stays a ``key_ref``.
There is no MCP action here; the future route calls this service.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.application.session import SessionRegistry
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secret import normalize_origin, origin_of_url
from pagehand.domain.transport import (
    BROWSER_CONTEXT_SCOPE,
    RetryDecision,
    build_basic_auth,
    build_client_cert,
    build_politeness,
    build_proxy,
    build_robots_paths,
    classify,
    origin_label,
    proxy_unavailable,
    robots_allowed,
    robots_error,
    validate_cert_facts,
)
from pagehand.domain.transport_bounds import TransportBounds
from pagehand.domain.transport_types import ApplyPlan, TransportPolicy
from pagehand.ports.clock import Clock
from pagehand.ports.transport import CertificateInspector, TransportProvider


class TransportService:
    def __init__(
        self,
        provider: TransportProvider,
        sessions: SessionRegistry,
        clock: Clock,
        *,
        audit: AuditLog | None = None,
        bounds: TransportBounds | None = None,
        inspector: CertificateInspector | None = None,
        pac_allowlist: Sequence[str] = (),
        engine_auth_schemes: Sequence[str] = ("basic",),
    ) -> None:
        self._provider = provider
        self._sessions = sessions
        self._clock = clock
        self._audit = audit
        self._bounds = bounds or TransportBounds()
        self._inspector = inspector
        self._pac_allowlist = tuple(pac_allowlist)
        self._engine_schemes = tuple(engine_auth_schemes)

    # -- status ------------------------------------------------------------

    def policy_for(self, profile_id: str) -> TransportPolicy:
        """Resolved per-profile policy for runtime decisions (guard, navigation)."""
        return self._provider.policy(profile_id)

    def status(self, session_id: str) -> dict[str, object]:
        session = self._sessions.get(session_id)
        payload = self._provider.status(session.profile_id)
        plan = self._provider.apply(session.profile_id)
        payload["session_id"] = session.session_id
        payload["apply"] = {
            "scope": plan.scope,
            "requires_new_context": plan.requires_new_context,
            "unsupported": list(plan.unsupported),
        }
        return payload

    # -- proxy -------------------------------------------------------------

    def set_proxy(self, session_id: str, proxy: Mapping[str, object]) -> dict[str, object]:
        session = self._sessions.get(session_id)
        spec = build_proxy(proxy, bounds=self._bounds, pac_allowlist=self._pac_allowlist)
        self._provider.set_proxy(session.profile_id, spec)
        self._audit_mutation(session_id, "set_proxy", mode=spec.mode)
        return self.status(session_id)

    def clear_proxy(self, session_id: str) -> dict[str, object]:
        session = self._sessions.get(session_id)
        self._provider.clear_proxy(session.profile_id)
        self._audit_mutation(session_id, "clear_proxy")
        return self.status(session_id)

    def proxy_failure(
        self, session_id: str, *, reason: str = "connect_refused"
    ) -> dict[str, object]:
        """Fail closed; only an explicit ``fallback_direct`` may go direct."""
        session = self._sessions.get(session_id)
        policy = self._provider.policy(session.profile_id)
        if policy.proxy is None:
            return {"proxy": None, "fallback": "none", "error": None, "direct_requests": 0}
        if not policy.proxy.fallback_direct:
            raise proxy_unavailable(reason)
        self._audit_mutation(session_id, "proxy_fallback_direct", mode="direct")
        return {
            "proxy": "unavailable",
            "fallback": "direct",
            "warning": "proxy failed; direct fallback was explicitly enabled",
            "audited": True,
            "direct_requests": 1,
            "error": None,
        }

    # -- client certificate ------------------------------------------------

    def set_client_cert(self, session_id: str, cert: Mapping[str, object]) -> dict[str, object]:
        session = self._sessions.get(session_id)
        spec = build_client_cert(cert, bounds=self._bounds)
        self._probe_cert(spec.cert, spec.key_ref)
        self._provider.set_client_cert(session.profile_id, spec)
        self._audit_mutation(session_id, "set_client_cert", mode="mtls")
        return self.status(session_id)

    def _probe_cert(self, cert: str, key_ref: str) -> None:
        if self._inspector is None:
            return
        facts = self._inspector.inspect(cert, key_ref)
        validate_cert_facts(facts, now_ms=self._clock.now_ms())

    # -- HTTP auth ---------------------------------------------------------

    def set_basic_auth(self, session_id: str, auth: Mapping[str, object]) -> dict[str, object]:
        session = self._sessions.get(session_id)
        spec = build_basic_auth(auth, bounds=self._bounds, engine_schemes=self._engine_schemes)
        self._provider.set_basic_auth(session.profile_id, spec)
        self._audit_mutation(session_id, "set_basic_auth", target_id=spec.origin, mode=spec.scheme)
        return self.status(session_id)

    def clear_basic_auth(self, session_id: str, origin: str) -> dict[str, object]:
        session = self._sessions.get(session_id)
        target = "all" if origin == "all" else normalize_origin(origin)
        removed = self._provider.clear_basic_auth(session.profile_id, target)
        self._audit_mutation(session_id, "clear_basic_auth", target_id=target, count=removed)
        payload = self.status(session_id)
        payload["cleared"] = removed
        return payload

    def basic_auth_for(self, session_id: str, url: str) -> dict[str, object] | None:
        """Exact-origin credentials for a navigation target; never cross-origin."""
        session = self._sessions.get(session_id)
        origin = origin_of_url(url)
        if not origin:
            return None
        auth = self._provider.policy(session.profile_id).auth_for(origin)
        return None if auth is None else auth.to_dict()

    # -- politeness and robots ---------------------------------------------

    def set_politeness(
        self, session_id: str, politeness: Mapping[str, object] | None
    ) -> dict[str, object]:
        session = self._sessions.get(session_id)
        current = self._provider.policy(session.profile_id).politeness
        spec = build_politeness(politeness, bounds=self._bounds, base=current)
        self._provider.set_politeness(session.profile_id, spec)
        self._audit_mutation(session_id, "set_politeness", mode="policy")
        return self.status(session_id)

    def set_robots(
        self,
        session_id: str,
        *,
        respect: bool,
        disallowed_paths: object = None,
    ) -> dict[str, object]:
        session = self._sessions.get(session_id)
        if not isinstance(respect, bool):
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "respect_robots must be a boolean",
                details={"param": "respect_robots"},
            )
        paths = build_robots_paths(disallowed_paths, bounds=self._bounds)
        self._provider.set_robots(session.profile_id, respect=respect, disallowed=paths)
        self._audit_mutation(session_id, "set_robots", mode="robots", count=len(paths))
        return self.status(session_id)

    def check_robots(self, session_id: str, url: str) -> dict[str, object]:
        session = self._sessions.get(session_id)
        policy = self._provider.policy(session.profile_id).politeness
        if robots_allowed(policy, url):
            return {
                "allowed": True,
                "respect_robots": policy.respect_robots,
                "origin": origin_label(url),
            }
        raise robots_error(url, policy.disallowed_paths)

    def note_request(self, session_id: str, url: str) -> dict[str, object]:
        session = self._sessions.get(session_id)
        label = self._provider.note_request(session.profile_id, url)
        return {
            "origin": label,
            "count": self._provider.counters(session.profile_id).get(label or "", 0),
        }

    def classify_response(
        self,
        session_id: str,
        *,
        status_code: int,
        read: bool,
        attempt: int,
        retry_after: object = None,
        elapsed_ms: int = 0,
        dispatched: bool = True,
    ) -> dict[str, object]:
        """Return a retry plan for a read, or raise ``RATE_LIMITED``."""
        session = self._sessions.get(session_id)
        policy = self._provider.policy(session.profile_id).politeness
        decision: RetryDecision = classify(
            policy,
            status=status_code,
            read=read,
            attempt=attempt,
            retry_after_value=retry_after,
            elapsed_ms=elapsed_ms,
            dispatched=dispatched,
        )
        payload = decision.to_dict()
        payload["status"] = status_code
        payload["method_class"] = "read" if read else "write"
        return payload

    # -- browser-context projection ---------------------------------------

    def apply(self, session_id: str, *, origin: str | None = None) -> ApplyPlan:
        session = self._sessions.get(session_id)
        return self._provider.apply(session.profile_id, origin=origin)

    def plan_for_profile(self, profile_id: str, *, origin: str | None = None) -> ApplyPlan:
        """The plan a *new* context for this profile would receive (T-870)."""
        return self._provider.apply(profile_id, origin=origin)

    # -- audit -------------------------------------------------------------

    def _audit_mutation(
        self,
        session_id: str,
        action: str,
        *,
        target_id: str | None = None,
        mode: str | None = None,
        count: int | None = None,
    ) -> None:
        if self._audit is None:
            return
        self._audit.record(
            AuditRecord(
                seq=0,
                tool="page_transport",
                action=action,
                session_id=session_id,
                element_id=None,
                snapshot_id=None,
                duration_ms=0,
                result="ok",
                target_id=target_id,
                count=count,
                mode=mode,
                scope=BROWSER_CONTEXT_SCOPE,
            )
        )


__all__ = ["TransportService"]
