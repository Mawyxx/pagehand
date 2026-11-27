"""Checkpoint service — autosave policy, explicit ticks, recovery and idle sweep.

Why: a long agent run must survive reasoning gaps. Autosave is a decision
(`should_checkpoint`) applied by `tick`; there are no threads and no sleeps.
A failed write keeps the previous seq (assignment happens only after success).
Recovery is the only disk -> live direction and always reports its lag.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.state import StateService
from pagehand.domain.auth_epoch import AuthEpochGuard
from pagehand.domain.checkpoint import (
    NO_CHECKPOINT_WARNING,
    Checkpoint,
    CheckpointPolicy,
    accept_checkpoint,
    next_seq,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.redact import redact_url
from pagehand.domain.state import StorageState
from pagehand.ports.clock import Clock


@dataclass(frozen=True, slots=True)
class Recovery:
    checkpoint: Checkpoint
    state: StorageState
    lag_ms: int
    warning: str = field(default=NO_CHECKPOINT_WARNING)

    def payload(self) -> dict[str, object]:
        return {
            "recovered": True,
            "checkpoint_seq": self.checkpoint.seq,
            "consistent": self.checkpoint.consistent,
            "last_url": redact_url(self.checkpoint.last_url),
            "tabs": [redact_url(item) for item in self.checkpoint.tabs],
            "lag_ms": self.lag_ms,
            "warnings": [self.warning],
        }


class CheckpointService:
    def __init__(
        self,
        state: StateService | None,
        clock: Clock,
        *,
        policy: CheckpointPolicy | None = None,
        audit: AuditLog | None = None,
        auth_epoch: Callable[[str], int] | None = None,
        auth_guard: AuthEpochGuard | None = None,
    ) -> None:
        self._state = state
        self._clock = clock
        self._policy = policy or CheckpointPolicy()
        self._audit = audit
        self._auth_epoch = auth_epoch
        self._auth_guard = auth_guard

    @property
    def policy(self) -> CheckpointPolicy:
        return self._policy

    @property
    def enabled(self) -> bool:
        return self._state is not None

    def should_checkpoint(
        self, session: Session, *, now_ms: int | None = None, forced: bool = False
    ) -> bool:
        now = self._now(now_ms)
        base = session.last_checkpoint_ms or session.created_ms
        return self._policy.should_checkpoint(
            session.actions_since_checkpoint, now - base, forced=forced
        )

    async def tick(
        self,
        session: Session,
        *,
        now_ms: int | None = None,
        forced: bool = False,
        consistent: bool = True,
    ) -> Checkpoint | None:
        if not self.enabled:
            return None
        now = self._now(now_ms)
        if not self.should_checkpoint(session, now_ms=now, forced=forced):
            return None
        return await self._persist(session, now=now, consistent=consistent)

    async def force(
        self,
        session: Session,
        *,
        reason: str = "manual",
        now_ms: int | None = None,
        consistent: bool = True,
    ) -> Checkpoint:
        if not self.enabled:
            raise PageHandError(
                ErrorCode.CHECKPOINT_FAILED,
                "state persistence is not configured",
                details={"session_id": session.session_id, "reason": "no_state_backend"},
            )
        checkpoint = await self._persist(session, now=self._now(now_ms), consistent=consistent)
        self._audit_checkpoint(session, checkpoint, reason)
        return checkpoint

    def recover(
        self, profile_id: str, *, now_ms: int | None = None, last_seq: int = 0
    ) -> Recovery | None:
        if self._state is None:
            raise PageHandError(
                ErrorCode.CHECKPOINT_FAILED,
                "state persistence is not configured",
                details={"profile_id": profile_id, "reason": "no_state_backend"},
            )
        now = self._now(now_ms)
        loaded = self._state.load_checkpoint(profile_id, now_ms=now)
        if loaded is None:
            return None
        if self._auth_guard is not None and self._auth_epoch is not None:
            self._auth_guard.assert_recoverable(
                profile_id,
                current_epoch=self._auth_epoch(profile_id),
                blob_epoch=loaded.checkpoint.auth_epoch,
            )
        accept_checkpoint(loaded.checkpoint.seq, last_seq)
        lag = max(0, now - loaded.checkpoint.at_ms)
        return Recovery(
            checkpoint=loaded.checkpoint,
            state=loaded.state,
            lag_ms=lag,
            warning=NO_CHECKPOINT_WARNING,
        )

    async def resume(
        self,
        sessions: SessionRegistry,
        session_id: str,
        *,
        now_ms: int | None = None,
    ) -> Recovery | None:
        state = self._state
        if state is None:
            raise PageHandError(
                ErrorCode.CHECKPOINT_FAILED,
                "state persistence is not configured",
                details={"session_id": session_id, "reason": "no_state_backend"},
            )
        session = sessions.peek(session_id)
        now = self._now(now_ms)
        recovery = self.recover(
            session.profile_id, now_ms=now, last_seq=max(0, session.checkpoint_seq - 1)
        )
        await sessions.resume(session_id, now_ms=now)
        if recovery is None:
            return None
        await state.restore(session, recovery.state)
        session.hydrated = True
        session.checkpoint_seq = recovery.checkpoint.seq
        session.last_checkpoint_ms = recovery.checkpoint.at_ms
        session.last_url = recovery.checkpoint.last_url
        session.tabs = recovery.checkpoint.tabs
        return recovery

    async def suspend_idle(
        self, sessions: SessionRegistry, *, now_ms: int | None = None
    ) -> list[str]:
        now = self._now(now_ms)
        candidates = sessions.idle_candidates(now)
        if candidates and not self.enabled:
            raise PageHandError(
                ErrorCode.CHECKPOINT_FAILED,
                "idle suspension requires state persistence",
                details={"reason": "no_state_backend", "sessions": len(candidates)},
            )
        suspended: list[str] = []
        for session in candidates:
            await self.force(
                session,
                reason="idle_suspend",
                now_ms=now,
                consistent=session.in_flight == 0,
            )
            # The force() await is a scheduling point: re-check after settle so a
            # task that started mid-sweep is never closed under itself (M3-FIX2).
            if sessions.is_busy(session):
                continue
            await sessions.suspend(session.session_id, now_ms=now)
            suspended.append(session.session_id)
        return suspended

    async def expire_due(
        self, sessions: SessionRegistry, *, now_ms: int | None = None
    ) -> list[str]:
        now = self._now(now_ms)
        expired: list[str] = []
        for session in sessions.lifetime_candidates(now):
            # A mid-action or task/job-owning session keeps its lease until it
            # settles; expiring under it would strand the in-flight work (T-405).
            if sessions.is_busy(session):
                continue
            if self.enabled:
                await self.force(
                    session,
                    reason="max_lifetime",
                    now_ms=now,
                    consistent=session.in_flight == 0,
                )
            if sessions.is_busy(session):
                continue
            sessions.expire(session.session_id, now_ms=now)
            expired.append(session.session_id)
        return expired

    async def checkpoint_all(
        self, sessions: SessionRegistry, *, reason: str, now_ms: int | None = None
    ) -> list[str]:
        if not self.enabled:
            return []
        now = self._now(now_ms)
        saved: list[str] = []
        failure: PageHandError | None = None
        for session in sessions.live():
            try:
                await self.force(
                    session, reason=reason, now_ms=now, consistent=session.in_flight == 0
                )
            except PageHandError as exc:
                if failure is None:
                    failure = exc
                continue
            saved.append(session.session_id)
        if failure is not None:
            raise failure
        return saved

    async def _persist(self, session: Session, *, now: int, consistent: bool) -> Checkpoint:
        if self._state is None:
            raise PageHandError(
                ErrorCode.CHECKPOINT_FAILED,
                "state persistence is not configured",
                details={"session_id": session.session_id},
            )
        url = session.page.url
        checkpoint = await self._state.checkpoint(
            session,
            seq=next_seq(session.checkpoint_seq),
            at_ms=now,
            last_url=url,
            tabs=session.tabs or (url,),
            consistent=consistent,
            now_ms=now,
            session_seq=session.checkpoint_seq,
        )
        session.checkpoint_seq = checkpoint.seq
        session.last_checkpoint_ms = now
        session.actions_since_checkpoint = 0
        session.last_url = checkpoint.last_url
        session.tabs = checkpoint.tabs
        return checkpoint

    def _audit_checkpoint(self, session: Session, checkpoint: Checkpoint, reason: str) -> None:
        if self._audit is None:
            return
        self._audit.record(
            AuditRecord(
                seq=0,
                tool="page_session",
                action="checkpoint",
                session_id=session.session_id,
                element_id=None,
                snapshot_id=None,
                duration_ms=0,
                result=f"seq:{checkpoint.seq}:{reason}:bytes:{checkpoint.bytes}",
            )
        )

    def _now(self, now_ms: int | None) -> int:
        return self._clock.now_ms() if now_ms is None else now_ms
