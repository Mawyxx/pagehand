"""Session administration mixin — pin, idle/lifetime queries and lease view.

Why: `SessionRegistry` owns live state, but pin/expiry queries and the audit edge
are a separate cohesive concern. The mixin expects the registry's `_sessions`,
`_clock`, `_audit`, `_leases` and `_idle_timeout_ms` plus `_require`/`_now`.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import TYPE_CHECKING, cast

from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.application.leases import LeaseRegistry
from pagehand.domain.checkpoint import (
    SessionEvent,
    SessionPhase,
    idle_due,
    lifetime_due,
    pin_deadline,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.transport_types import ApplyPlan, context_options
from pagehand.ports.browser import BrowserOptions
from pagehand.ports.clock import Clock

if TYPE_CHECKING:
    from pagehand.application.session import Session

SessionList = list["Session"]
# Staging seam (K1/A06): callables take the profile **id**; the composition
# adapter owns the jail partition key.
StagingPrepare = Callable[[str, str, int], str]
StagingRelease = Callable[[str, str], None]
AsyncCloseHook = Callable[[str], Awaitable[None]]


class SessionAdminMixin:
    _default_options: BrowserOptions

    def _now(self, now_ms: int | None) -> int:
        return self._clock.now_ms() if now_ms is None else now_ms

    def _options(
        self,
        options: BrowserOptions | None,
        context_mode: str,
        home_dir: str,
        profile_id: str = "",
        *,
        session_id: str = "",
        epoch: int = 0,
    ) -> BrowserOptions:
        base = self._with_transport(options or self._default_options, profile_id)
        if context_mode != "persistent":
            # No ``downloads_path`` on ``new_context``; the temp is not the jail.
            return base
        resolved = replace(base, persistent=True, user_data_dir=home_dir)
        staging = self._staging_path(profile_id, session_id, epoch)
        return resolved if not staging else replace(resolved, downloads_path=staging)

    def _staging_path(self, profile_id: str, session_id: str, epoch: int) -> str:
        prepare = self._download_layout_prepare
        if prepare is None or not session_id:
            return ""
        path = str(prepare(profile_id, session_id, epoch) or "")
        return path if path.strip() else ""

    def _release_staging(self, profile_id: str, session_id: str) -> None:
        release = self._download_layout_release
        if release is None or not session_id:
            return
        try:
            release(profile_id, session_id)
        except Exception:  # startup sweep is the backstop (ARCH §9)
            self._release_failures += 1

    def _with_transport(self, base: BrowserOptions, profile_id: str) -> BrowserOptions:
        """Project the profile transport policy onto the *next* context (T-870)."""
        resolver = self._transport_options
        if resolver is None:
            return base
        extras = context_options(resolver(profile_id))
        if not extras:
            return base
        certificates = cast("list[dict[str, object]]", extras.get("client_certificates") or [])
        return replace(
            base,
            proxy=cast("dict[str, object] | None", extras.get("proxy")),
            http_credentials=cast("dict[str, object] | None", extras.get("http_credentials")),
            client_certificates=tuple(certificates),
        )

    _sessions: dict[str, Session]
    _by_profile: dict[str, str]
    _clock: Clock
    _audit: AuditLog | None
    _leases: LeaseRegistry | None
    _idle_timeout_ms: int
    _busy_probe: Callable[[str], bool] | None
    _close_hooks: list[Callable[[str], None]]
    _release_failures: int
    _require: Callable[[str], Session]
    close: Callable[[str], Awaitable[Session]]
    _network_binder: Callable[[Session], Awaitable[None]] | None = None
    _route_binder: Callable[[Session], Awaitable[None]] | None = None
    _download_binder: Callable[[Session], Awaitable[None]] | None = None
    _download_layout_prepare: StagingPrepare | None = None
    _download_layout_release: StagingRelease | None = None
    _transport_options: Callable[[str], ApplyPlan] | None = None

    def add_close_hook(self, hook: Callable[[str], None]) -> None:
        """Register a release callback for per-session runtime state (recorder)."""
        self._close_hooks.append(hook)

    def set_transport_options(self, resolver: Callable[[str], ApplyPlan]) -> None:
        """Wire the per-profile transport plan used at context creation."""
        self._transport_options = resolver

    def set_network_binder(self, binder: Callable[[Session], Awaitable[None]]) -> None:
        """Wire the network recorder bridge after the shared ingest exists."""
        self._network_binder = binder

    def set_route_binder(self, binder: Callable[[Session], Awaitable[None]]) -> None:
        """Wire the context route bridge; installed after the network bridge."""
        self._route_binder = binder

    def set_download_binder(self, binder: Callable[[Session], Awaitable[None]]) -> None:
        """Wire the download bridge; installed after the routes (ARCH §9)."""
        self._download_binder = binder

    def set_download_layout(self, prepare: StagingPrepare, release: StagingRelease) -> None:
        """Wire the staging layout seam; the session layer stays adapter-free (K1)."""
        self._download_layout_prepare = prepare
        self._download_layout_release = release

    async def _bind_network(self, session: Session) -> None:
        binder = self._network_binder
        if binder is not None:
            # Awaited: the WebSocket route install must exist before the page
            # opens a socket (ADR 0067).
            await binder(session)

    async def _bind_routes(self, session: Session) -> None:
        binder = self._route_binder
        if binder is not None:
            await binder(session)

    async def _bind_downloads(self, session: Session) -> None:
        binder = self._download_binder
        if binder is not None:
            await binder(session)

    def _release_state(self, session_id: str) -> None:
        """One owner for the session-close fan-out; hooks are idempotent."""
        for hook in self._close_hooks:
            hook(session_id)

    def live_for(self, profile_id: str) -> Session | None:
        """Derived-status input: only a live process session makes a profile active."""
        session_id = self._by_profile.get(profile_id)
        return None if session_id is None else self._sessions.get(session_id)

    async def close_all(self) -> None:
        for session_id in list(self._sessions):
            await self.close(session_id)

    def peek(self, session_id: str) -> Session:
        """Read a session without touching or rejecting its phase (recovery path)."""
        return self._require(session_id)

    def pause(self, session_id: str, *, handoff_id: str, now_ms: int | None = None) -> Session:
        """Pause for a handoff; a second pause is refused by the coordinator, not here."""
        session = self._require(session_id)
        phase = session.phase()
        if phase in {SessionPhase.ACTIVE, SessionPhase.IDLE}:
            session.transition(SessionEvent.PAUSE, self._now(now_ms))
        elif phase is not SessionPhase.PAUSED:
            raise PageHandError(
                ErrorCode.SESSION_BUSY,
                "session lifecycle does not allow a handoff pause",
                details={"session_id": session_id, "phase": phase.value},
            )
        session.handoff_id = handoff_id
        return session

    def unpause(self, session_id: str, *, now_ms: int | None = None) -> Session:
        session = self._require(session_id)
        if session.phase() is SessionPhase.PAUSED:
            session.transition(SessionEvent.UNPAUSE, self._now(now_ms))
        session.handoff_id = ""
        return session

    def pin(self, session_id: str, ttl_ms: int, *, now_ms: int | None = None) -> Session:
        session = self._require(session_id)
        deadline = pin_deadline(self._now(now_ms), ttl_ms)
        session.pinned_until_ms = max(session.pinned_until_ms, deadline)
        if self._audit is not None:
            self._audit.record(
                AuditRecord(
                    seq=0,
                    tool="page_session",
                    action="pin",
                    session_id=session_id,
                    element_id=None,
                    snapshot_id=None,
                    duration_ms=0,
                    result=f"pin_until:{session.pinned_until_ms}",
                )
            )
        return session

    def idle_candidates(self, now_ms: int) -> SessionList:
        return [
            session
            for session in self._sessions.values()
            if session.phase() in {SessionPhase.ACTIVE, SessionPhase.IDLE}
            and not self.is_busy(session)
            and idle_due(
                session.last_seen_ms,
                now_ms,
                self._idle_timeout_ms,
                pinned_until_ms=session.pinned_until_ms,
            )
        ]

    def is_busy(self, session: Session) -> bool:
        """A mid-action or task/job-owning session must never be suspended."""
        if session.in_flight > 0:
            return True
        if self._leases is not None and self._leases.in_flight(session.session_id) > 0:
            return True
        probe = self._busy_probe
        return bool(probe is not None and probe(session.session_id))

    def set_busy_probe(self, probe: Callable[[str], bool] | None) -> None:
        """Wire the task/job activity source; the idle sweep must see it."""
        self._busy_probe = probe

    def attach_ready(self, session: Session, owner_id: str) -> Session:
        """Attach never returns a closed page or another owner's session."""
        if session.phase() is SessionPhase.EXPIRED:
            raise PageHandError(
                ErrorCode.SESSION_EXPIRED,
                "session lifetime ended; recover from the checkpoint",
                details={"session_id": session.session_id, "recoverable": True},
            )
        if session.phase() is SessionPhase.SUSPENDED:
            raise PageHandError(
                ErrorCode.SESSION_PAUSED,
                "session is suspended; resume it from the checkpoint",
                details={
                    "session_id": session.session_id,
                    "recoverable": True,
                    "resumable": True,
                },
            )
        if session.owner_id != owner_id:
            raise PageHandError(
                ErrorCode.SESSION_LEASED,
                "session is owned by another agent; attach is refused",
                details={
                    "profile_id": session.profile_id,
                    "session_id": session.session_id,
                    "owner": session.owner_id,
                    "required_owner": owner_id,
                },
            )
        session.touch(self._now(None))
        return session

    def lifetime_candidates(self, now_ms: int) -> SessionList:
        return [
            session
            for session in self._sessions.values()
            if session.phase() is not SessionPhase.CLOSED
            and lifetime_due(session.created_ms, now_ms, session.max_lifetime_ms)
        ]

    def expire(self, session_id: str, *, now_ms: int | None = None) -> Session:
        session = self._require(session_id)
        session.transition(SessionEvent.EXPIRE, self._now(now_ms))
        return session

    def leases(self) -> LeaseRegistry | None:
        return self._leases
