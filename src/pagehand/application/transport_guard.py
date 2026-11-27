"""Runtime transport guard — the one policy gate between intent and traffic.

Why: ``TransportService`` owns the per-profile configuration and its audit; the
guard is the application owner that applies that policy to an actual navigation
or action. Before this module existed the 429/robots/proxy rules were only
readable through ``page_transport`` and never reached traffic.

Rules owned here (TRANSPORT §1/§4, T-876…T-878):
  * robots is opt-in; a disallowed target fails before dispatch;
  * a read navigation retries ``429``/``503`` inside one budget with the
    ``Retry-After`` delay capped; a write is never retried;
  * a proxy failure fails closed unless ``fallback_direct`` was explicit;
  * automated navigation is paced and bounded per origin (no global proxy and no
    global concurrency).

The guard is transport-only: it never touches page content, never logs a value
and keeps bounded origin labels (A19/B03).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.application.session import Session
from pagehand.application.transport_origin import OriginPacer
from pagehand.domain.errors import PageHandError
from pagehand.domain.model import Navigation
from pagehand.domain.transport import (
    BROWSER_CONTEXT_SCOPE,
    RETRYABLE_STATUS,
    RetryDecision,
    classify,
    proxy_failure_reason,
    proxy_unavailable,
    rate_limited,
    robots_allowed,
    robots_error,
)
from pagehand.domain.transport_bounds import TransportBounds
from pagehand.domain.transport_types import PolitenessPolicy, TransportPolicy
from pagehand.ports.clock import Clock, Sleeper

PolicySource = Callable[[str], TransportPolicy]
Dispatch = Callable[[], Awaitable[Navigation]]


class TransportGuard:
    """Apply robots, pacing, 429 and proxy policy to a navigation/action."""

    def __init__(
        self,
        policy_for: PolicySource,
        clock: Clock,
        sleeper: Sleeper | None = None,
        *,
        audit: AuditLog | None = None,
        bounds: TransportBounds | None = None,
    ) -> None:
        self._policy_for = policy_for
        self._clock = clock
        self._sleeper = sleeper
        self._audit = audit
        limits = bounds or TransportBounds()
        # One bounded map keyed by (session, origin): concurrency and pacing are
        # per origin, never global (TRANSPORT §4).
        self._pacer = OriginPacer(clock, sleeper, cap=limits.counters_cap)

    # -- reads -------------------------------------------------------------

    def policy(self, session: Session) -> TransportPolicy:
        return self._policy_for(session.profile_id)

    # -- robots ------------------------------------------------------------

    def check_robots(self, session: Session, url: str, *, action: str = "navigation") -> None:
        """Fail before dispatch when the opt-in robots policy disallows the path."""
        policy = self.policy(session).politeness
        if robots_allowed(policy, url):
            return
        self._record(session, "robots_blocked", "blocked", mode=self._mode("robots", action))
        raise robots_error(url, policy.disallowed_paths)

    # -- navigation --------------------------------------------------------

    async def navigate(
        self,
        session: Session,
        url: str,
        dispatch: Dispatch,
        *,
        action: str = "navigation",
        robots: bool = True,
    ) -> Navigation:
        """Dispatch one idempotent navigation inside robots, pacing and 429 budget."""
        policy = self.policy(session).politeness
        if robots:
            self.check_robots(session, url, action=action)
        started = self._clock.monotonic_ms()
        attempt = 0
        while True:
            async with self._pacer.slot(session.session_id, url, policy):
                try:
                    navigation = await dispatch()
                except Exception as exc:
                    self.raise_proxy_failure(session, exc, action=action)
                    raise
            decision = self._read_decision(
                session,
                navigation,
                policy,
                attempt=attempt,
                started_ms=started,
                action=action,
            )
            if not decision.retry:
                return navigation
            attempt += 1
            self._record(
                session,
                "rate_limited_retry",
                "retry",
                mode=self._mode("read", action),
                count=attempt,
            )
            if self._sleeper is None:
                # No sanctioned wait owner: report exhaustion rather than spin.
                raise rate_limited(
                    attempt=attempt,
                    retry_after_ms=decision.delay_ms,
                    dispatched=True,
                    safe_to_retry_action=False,
                    method_class="read",
                )
            await self._sleeper.sleep_ms(decision.delay_ms)

    def _read_decision(
        self,
        session: Session,
        navigation: Navigation,
        policy: PolitenessPolicy,
        *,
        attempt: int,
        started_ms: int,
        action: str,
    ) -> RetryDecision:
        try:
            return classify(
                policy,
                status=navigation.status,
                read=True,
                attempt=attempt,
                retry_after_value=navigation.retry_after,
                elapsed_ms=self._clock.monotonic_ms() - started_ms,
                dispatched=True,
            )
        except PageHandError:
            self._record(
                session,
                "rate_limited",
                "blocked",
                mode=self._mode("read", action),
                count=attempt + 1,
            )
            raise

    # -- writes ------------------------------------------------------------

    def check_act_result(
        self, session: Session, navigation: Navigation, *, action: str = "act"
    ) -> None:
        """A write that observed 429/503 is reported, never re-dispatched (T-877)."""
        if navigation.status not in RETRYABLE_STATUS:
            return
        policy = self.policy(session).politeness
        try:
            classify(
                policy,
                status=navigation.status,
                read=False,
                attempt=0,
                retry_after_value=navigation.retry_after,
                elapsed_ms=0,
                dispatched=True,
            )
        except PageHandError:
            self._record(
                session,
                "rate_limited",
                "blocked",
                mode=self._mode("write", action),
                count=1,
            )
            raise

    # -- proxy -------------------------------------------------------------

    def raise_proxy_failure(
        self, session: Session, exc: BaseException, *, action: str = "navigation"
    ) -> None:
        """Fail closed on a proxy error; only explicit ``fallback_direct`` goes direct."""
        policy = self.policy(session)
        if policy.proxy is None:
            return
        reason = proxy_failure_reason(str(exc))
        if reason is None:
            return
        if policy.proxy.fallback_direct:
            self._record(
                session,
                "proxy_fallback_direct",
                "ok",
                mode=self._mode("direct", action),
            )
            return
        self._record(
            session,
            "proxy_unavailable",
            "blocked",
            mode=self._mode(reason, action),
        )
        raise proxy_unavailable(reason)

    def proxy_error(
        self, session: Session, exc: BaseException, *, action: str = "act"
    ) -> PageHandError | None:
        """Action-edge variant of :meth:`raise_proxy_failure` (no raise)."""
        try:
            self.raise_proxy_failure(session, exc, action=action)
        except PageHandError as failure:
            return failure
        return None

    # -- audit -------------------------------------------------------------

    def _mode(self, reason: str, action: str) -> str:
        return f"{reason}:{action}"[:64]

    def _record(
        self,
        session: Session,
        name: str,
        result: str,
        *,
        mode: str | None = None,
        count: int | None = None,
    ) -> None:
        if self._audit is None:
            return
        self._audit.record(
            AuditRecord(
                seq=0,
                tool="page_transport",
                action=name,
                session_id=session.session_id,
                element_id=None,
                snapshot_id=None,
                duration_ms=0,
                result=result,
                target_id=None,
                count=count,
                mode=mode,
                scope=BROWSER_CONTEXT_SCOPE,
            )
        )


__all__ = ["PolicySource", "TransportGuard"]
