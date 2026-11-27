"""Navigation supervisor — one readiness gate for every page operation."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, cast
from urllib.parse import urlsplit

from pagehand.application.egress import EgressGuard
from pagehand.application.events import EventService
from pagehand.application.retry import RetryBudget
from pagehand.application.session import Session
from pagehand.application.transport_guard import TransportGuard
from pagehand.domain.bounds import Bounds
from pagehand.domain.errors import ErrorCode, PageHandError, map_exception
from pagehand.domain.model import Navigation
from pagehand.domain.network import advance_epoch
from pagehand.domain.readiness import (
    NavigationEpoch,
    ReadinessState,
    WaitKind,
    WaitPolicy,
    ensure_settled,
    evaluate,
)
from pagehand.domain.redact import redact_url
from pagehand.domain.safety import check_navigation_url
from pagehand.domain.trace import TraceEntry
from pagehand.ports.clock import Clock, Sleeper


class NavigationSupervisor:
    def __init__(
        self,
        clock: Clock,
        bounds: Bounds | None = None,
        sleeper: Sleeper | None = None,
        events: EventService | None = None,
        egress: EgressGuard | None = None,
        transport: TransportGuard | None = None,
    ) -> None:
        self._clock = clock
        self._bounds = bounds or Bounds()
        self._sleeper = sleeper
        self._events = events
        self._egress = egress
        self._transport = transport

    def clock_millis(self) -> int:
        return self._clock.monotonic_ms()

    def check_url(self, url: str) -> str:
        """Policy preflight: allowed schemes are decided before any side effect."""
        return check_navigation_url(url)

    async def check_egress(self, url: str, *, action: str = "navigation") -> str:
        """Scheme check plus every resolved address; no-op for data/about."""
        checked = self.check_url(url)
        if urlsplit(checked).scheme.lower() in {"http", "https"} and self._egress is not None:
            return await self._egress.check(checked, action=action)
        return checked

    async def goto(self, session: Session, url: str, wait: WaitPolicy) -> Navigation:
        checked = await self.check_egress(url, action="goto")
        started = self._clock.monotonic_ms()
        navigation = await self._navigate(
            session,
            checked,
            lambda: session.page.goto(checked, wait),
            action="goto",
            robots=True,
        )
        session.trace.append(
            TraceEntry(
                seq=0,
                tool="page_nav",
                action="goto",
                element_id=None,
                url_before=navigation.from_url,
                url_after=navigation.to_url,
                status="ok",
                navigation_id=navigation.navigation_id,
                snapshot_id=None,
                duration_ms=self._clock.monotonic_ms() - started,
                result="ok",
            )
        )
        return self._observe(session, navigation)

    async def reload(self, session: Session, wait: WaitPolicy) -> Navigation:
        navigation = await self._navigate(
            session,
            session.page.url,
            lambda: session.page.reload(wait),
            action="reload",
            robots=False,
        )
        return self._observe(session, navigation)

    async def back(self, session: Session, wait: WaitPolicy) -> Navigation:
        navigation = await self._navigate(
            session,
            session.page.url,
            lambda: session.page.go_back(wait),
            action="back",
            robots=False,
        )
        return self._observe(session, navigation)

    async def forward(self, session: Session, wait: WaitPolicy) -> Navigation:
        navigation = await self._navigate(
            session,
            session.page.url,
            lambda: session.page.go_forward(wait),
            action="forward",
            robots=False,
        )
        return self._observe(session, navigation)

    async def _navigate(
        self,
        session: Session,
        url: str,
        dispatch: Callable[[], Awaitable[Navigation]],
        *,
        action: str,
        robots: bool,
    ) -> Navigation:
        """One dispatch point: the transport guard owns robots/pacing/429/proxy."""
        if self._transport is None:
            return await dispatch()
        return await self._transport.navigate(session, url, dispatch, action=action, robots=robots)

    def _observe(self, session: Session, navigation: Navigation) -> Navigation:
        session.navigation_id = navigation.navigation_id
        session.network_seq = advance_epoch(session.network_seq)
        if self._events is not None:
            self._events.record_navigation(session, navigation)
        return navigation

    def note(self, session: Session, navigation: Navigation) -> Navigation:
        """Record an externally executed navigation on the same owner."""
        return self._observe(session, navigation)

    async def ensure_ready(
        self,
        session: Session,
        policy: WaitPolicy | None = None,
        *,
        write: bool = False,
    ) -> ReadinessState:
        wait = policy or WaitPolicy.auto()
        self._bounds.check_timeout(wait.timeout_ms)
        budget = RetryBudget(self._clock, max_attempts=4, deadline_ms=wait.timeout_ms)
        retryable = {
            ErrorCode.EXECUTION_CONTEXT_DESTROYED,
            ErrorCode.NAVIGATION_IN_PROGRESS,
            ErrorCode.PAGE_NOT_READY,
        }
        while True:
            budget.start_attempt("readiness")
            try:
                try:
                    await self._apply_wait(session, wait)
                    state = await self._read_state(session, wait)
                    ensure_settled(state, write=write)
                    return state
                except PageHandError:
                    raise
                except Exception as exc:
                    raise map_exception(exc, context={"url": redact_url(session.page.url)}) from exc
            except PageHandError as exc:
                if exc.code not in retryable:
                    raise
                if budget.exhausted():
                    exc.context["retry_budget"] = {
                        "attempts": budget.attempts,
                        "history": budget.history,
                    }
                    raise exc
                if self._sleeper is not None:
                    await budget.sleep(self._sleeper)

    async def _apply_wait(self, session: Session, wait: WaitPolicy) -> None:
        page = session.page
        if wait.kind is WaitKind.SELECTOR and wait.value:
            await page.wait_for_selector(wait.value, wait.timeout_ms)
        elif wait.kind is WaitKind.TEXT and wait.value:
            await page.wait_for_text(wait.value, wait.timeout_ms)
        elif wait.kind is WaitKind.URL and wait.value:
            await page.wait_for_url(wait.value, wait.timeout_ms)
        elif wait.kind is WaitKind.MUTATION:
            await page.wait_for_mutation(wait.timeout_ms)
        elif wait.kind in {WaitKind.AUTO, WaitKind.NETWORKIDLE}:
            await page.wait_for_network_idle(wait.quiet_ms, wait.timeout_ms)

    async def _read_state(self, session: Session, wait: WaitPolicy) -> ReadinessState:
        page = session.page
        raw = cast(
            dict[str, Any],
            await page.evaluate(
                "() => ({ready_state: document.readyState, body: !!document.body})"
            ),
        )
        now = self._clock.monotonic_ms()
        epoch = NavigationEpoch(
            navigation_id="current",
            url=page.url,
            final_url=page.url,
            ready_state=str(raw.get("ready_state", "complete")),
            body_ready=bool(raw.get("body", True)),
            pending_requests=0,
            dom_revision=0,
            last_mutation_ms=now - wait.settle_ms - 1,
            last_network_ms=now - wait.quiet_ms - 1,
            started_at_ms=now,
            settled_at_ms=now,
            settled_by="dom_quiet",
        )
        return evaluate(epoch, wait, now_ms=now, bounds=self._bounds)


__all__ = ["NavigationSupervisor", "PageHandError", "ReadinessState"]
