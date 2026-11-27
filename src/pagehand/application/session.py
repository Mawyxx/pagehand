"""Session registry — the single owner of live session/tab state and phases."""

from __future__ import annotations

import asyncio
import builtins
from collections.abc import Callable

from pagehand.application.audit import AuditLog
from pagehand.application.leases import LeaseRegistry
from pagehand.application.session_admin import AsyncCloseHook, SessionAdminMixin
from pagehand.application.session_record import Session as Session
from pagehand.domain.checkpoint import IDLE_TIMEOUT_MS, SessionEvent, SessionPhase
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.redact import redact_url
from pagehand.ports.browser import BrowserDriver, BrowserOptions, PageHandle
from pagehand.ports.clock import Clock
from pagehand.ports.ids import IdGenerator


class SessionRegistry(SessionAdminMixin):
    def __init__(
        self,
        driver: BrowserDriver,
        clock: Clock,
        ids: IdGenerator,
        default_options: BrowserOptions | None = None,
        *,
        leases: LeaseRegistry | None = None,
        audit: AuditLog | None = None,
        idle_timeout_ms: int = IDLE_TIMEOUT_MS,
    ) -> None:
        self._driver = driver
        self._clock = clock
        self._ids = ids
        self._default_options = default_options or BrowserOptions()
        self._leases = leases
        self._audit = audit
        self._idle_timeout_ms = idle_timeout_ms
        self._busy_probe: Callable[[str], bool] | None = None
        self._sessions: dict[str, Session] = {}
        self._by_profile: dict[str, str] = {}
        self._close_hooks: list[Callable[[str], None]] = []
        self._async_close_hooks: list[AsyncCloseHook] = []
        self._async_suspend_hooks: list[AsyncCloseHook] = []
        self._release_failures = 0
        self._lock = asyncio.Lock()

    @property
    def release_failures(self) -> int:
        """Counted cleanup failures (staging or an async hook); close still succeeds."""
        return self._release_failures

    def add_async_close_hook(self, hook: AsyncCloseHook) -> None:
        """Register an awaited release callback (download finalization)."""
        self._async_close_hooks.append(hook)

    def add_async_suspend_hook(self, hook: AsyncCloseHook) -> None:
        """Register an awaited suspend callback (finalize unsaved, keep saved)."""
        self._async_suspend_hooks.append(hook)

    async def _release_async_state(self, session_id: str) -> None:
        """Awaited release after ``page.close``; one failure never fails the close."""
        await self._run_async_hooks(self._async_close_hooks, session_id)

    async def _release_async_suspend_state(self, session_id: str) -> None:
        """Awaited suspend hooks; only ``close`` runs the full release list."""
        await self._run_async_hooks(self._async_suspend_hooks, session_id)

    async def _run_async_hooks(self, hooks: list[AsyncCloseHook], session_id: str) -> None:
        for hook in list(hooks):
            try:
                await hook(session_id)
            except Exception:  # audit/counter, never a caller-visible lifecycle error
                self._release_failures += 1

    async def open(
        self,
        *,
        profile_id: str = "default",
        profile_name: str = "",
        owner_id: str = "agent",
        options: BrowserOptions | None = None,
        attach: bool = False,
        context_mode: str = "ephemeral",
        max_lifetime_ms: int = 0,
        home_dir: str = "",
    ) -> Session:
        async with self._lock:
            existing = self._by_profile.get(profile_id)
            if existing is not None:
                session = self._sessions[existing]
                if session.context_mode != context_mode:
                    raise PageHandError(
                        ErrorCode.PROFILE_BUSY,
                        "profile is already used with a different context mode",
                        details={
                            "profile_id": profile_id,
                            "session_id": existing,
                            "existing_mode": session.context_mode,
                            "requested_mode": context_mode,
                            "attachable": False,
                        },
                    )
                if attach:
                    return self.attach_ready(session, owner_id)
                raise PageHandError(
                    ErrorCode.PROFILE_BUSY,
                    "profile already has a live session",
                    details={
                        "profile_id": profile_id,
                        "session_id": existing,
                        "attachable": True,
                    },
                )
            session_id = self._ids.session()
            page = await self._open_page(
                options, context_mode, home_dir, profile_id, session_id=session_id, epoch=0
            )
            now = self._clock.now_ms()
            session = Session(
                session_id=session_id,
                profile_id=profile_id,
                profile_name=profile_name,
                owner_id=owner_id,
                page=page,
                tab_id=self._ids.tab(),
                created_ms=now,
                last_seen_ms=now,
                context_mode=context_mode,
                max_lifetime_ms=max_lifetime_ms,
                last_url=page.url,
                tabs=(page.url,),
                home_dir=home_dir,
            )
            self._sessions[session.session_id] = session
            self._by_profile[profile_id] = session.session_id
            try:
                await self._bind_network(session)
                await self._bind_routes(session)
                await self._bind_downloads(session)
            except BaseException:
                # Fail closed: a partially bound capture is never returned.
                self._sessions.pop(session.session_id, None)
                self._by_profile.pop(profile_id, None)
                await page.close()
                self._release_downloads(session)
                await self._release_async_state(session.session_id)
                self._release_state(session.session_id)
                raise
            return session

    async def _open_page(
        self,
        options: BrowserOptions | None,
        context_mode: str,
        home_dir: str,
        profile_id: str,
        *,
        session_id: str,
        epoch: int,
    ) -> PageHandle:
        """One context creation; a failed open releases the staging it prepared."""
        try:
            return await self._driver.open_page(
                self._options(
                    options,
                    context_mode,
                    home_dir,
                    profile_id,
                    session_id=session_id,
                    epoch=epoch,
                )
            )
        except BaseException:
            self._release_downloads_for(profile_id, session_id, context_mode)
            raise

    def _release_downloads(self, session: Session) -> None:
        self._release_downloads_for(session.profile_id, session.session_id, session.context_mode)

    def _release_downloads_for(self, profile_id: str, session_id: str, context_mode: str) -> None:
        """Only a persistent context owns a PageHand staging tree (ARCH §4.1)."""
        if context_mode == "persistent":
            self._release_staging(profile_id, session_id)

    def get(self, session_id: str, *, allow_paused: bool = False) -> Session:
        session = self._require(session_id)
        if session.phase() is SessionPhase.EXPIRED:
            raise PageHandError(
                ErrorCode.SESSION_EXPIRED,
                "session reached its configured lifetime; recover from the checkpoint",
                details={
                    "session_id": session_id,
                    "recoverable": True,
                    "checkpoint_seq": session.checkpoint_seq,
                    "last_url": redact_url(session.last_url),
                    "tabs": [redact_url(item) for item in session.tabs],
                },
            )
        if session.phase() is SessionPhase.PAUSED and not allow_paused:
            raise PageHandError(
                ErrorCode.SESSION_PAUSED,
                "session is paused by the handoff coordinator; resume or cancel it",
                details={
                    "session_id": session_id,
                    "handoff_id": session.handoff_id,
                    "resumable": True,
                },
            )
        if session.phase() is SessionPhase.SUSPENDED and not allow_paused:
            raise PageHandError(
                ErrorCode.SESSION_PAUSED,
                "session is suspended; resume it from the checkpoint",
                details={
                    "session_id": session_id,
                    "recoverable": True,
                    "resumable": True,
                },
            )
        session.touch(self._clock.now_ms())
        return session

    async def close(self, session_id: str) -> Session:
        session = self._require(session_id)
        if session.phase() is not SessionPhase.CLOSED:
            session.transition(SessionEvent.CLOSE, self._clock.now_ms())
        await session.page.close()
        self._release_downloads(session)
        await self._release_async_state(session_id)
        self._sessions.pop(session_id, None)
        self._by_profile.pop(session.profile_id, None)
        self._release_state(session_id)
        return session

    def list(self) -> list[dict[str, object]]:
        return [session.info() for session in self._sessions.values()]

    def live(self) -> builtins.list[Session]:
        return [
            session
            for session in self._sessions.values()
            if session.phase() in {SessionPhase.ACTIVE, SessionPhase.IDLE}
        ]

    def touch(self, session_id: str) -> Session:
        session = self._require(session_id)
        session.touch(self._clock.now_ms())
        return session

    async def suspend(self, session_id: str, *, now_ms: int | None = None) -> Session:
        session = self._require(session_id)
        if self.is_busy(session):
            raise PageHandError(
                ErrorCode.SESSION_BUSY,
                "session has an action or task in flight; suspend after it settles",
                details={"session_id": session_id, "in_flight": session.in_flight},
            )
        session.transition(SessionEvent.SUSPEND, self._now(now_ms))
        await session.page.close()
        self._release_downloads(session)
        await self._release_async_suspend_state(session_id)
        return session

    async def resume(self, session_id: str, *, now_ms: int | None = None) -> Session:
        session = self._require(session_id)
        session.transition(SessionEvent.RESUME, self._now(now_ms))
        # A new epoch owns a fresh staging directory; the old one is dropped now
        # so the engine cannot keep writing into a released tree (ARCH §4.1).
        session.download_epoch += 1
        self._release_downloads(session)
        page = await self._open_page(
            None,
            session.context_mode,
            session.home_dir,
            session.profile_id,
            session_id=session.session_id,
            epoch=session.download_epoch,
        )
        session.page = page
        session.hydrated = False
        session.last_url = page.url
        session.tabs = (page.url,)
        await self._bind_network(session)
        await self._bind_routes(session)
        await self._bind_downloads(session)
        return session

    def _require(self, session_id: str) -> Session:
        session = self._sessions.get(session_id)
        if session is None:
            raise PageHandError(
                ErrorCode.SESSION_NOT_FOUND,
                "session not found",
                details={"session_id": session_id},
            )
        return session
