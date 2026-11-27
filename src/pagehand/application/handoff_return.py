"""Handoff return path — token, atomic checkpoint, snapshot, resume, exactly once.

Why: the human return is the only path that resumes a paused session. It must
verify the console-only token, checkpoint before any snapshot/resume, and
resolve the already-claimed handoff once. A detached client can attach later
and receive the same stored terminal result within its TTL.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING

from pagehand.application.handoff_result import (
    completed_payload,
    diff_payload,
    navigation_payload,
    snapshot_payload,
)
from pagehand.application.handoff_support import _checked, _Handoff, _note
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.handoff import HandoffState, active, terminal

if TYPE_CHECKING:
    from pagehand.application.checkpoint import CheckpointService
    from pagehand.application.session import Session, SessionRegistry
    from pagehand.application.snapshot import SnapshotService
    from pagehand.ports.clock import Clock
    from pagehand.ports.tokens import TokenSource


class HandoffReturnMixin:
    _handoffs: dict[str, _Handoff]
    _resume_tokens: dict[str, str]
    _sessions: SessionRegistry
    _snapshots: SnapshotService
    _checkpoints: CheckpointService
    _clock: Clock
    _tokens: TokenSource
    _claim: Callable[[_Handoff], bool]
    _finish: Callable[..., None]
    _event: Callable[[str, _Handoff], None]
    _audit_event: Callable[[str, _Handoff, str], None]
    _find: Callable[[str | None], _Handoff | None]
    _expired: Callable[[_Handoff], bool]
    _peek: Callable[[str], Session | None]
    _session: Callable[[_Handoff], Session]
    _terminal_error: Callable[[_Handoff], PageHandError]
    _token_invalid: Callable[[], PageHandError]
    _result_expired: Callable[[_Handoff], PageHandError]
    _failed: Callable[[_Handoff, PageHandError | None], PageHandError]
    waiting_payload: Callable[[_Handoff], dict[str, object]]
    mark_detached: Callable[[str], dict[str, object]]

    async def attach(self, handoff_id: str | None, *, wait: bool = True) -> dict[str, object]:
        handoff = self._find(handoff_id)
        if handoff is None:
            raise PageHandError(
                ErrorCode.HANDOFF_RESULT_EXPIRED,
                "handoff result is unknown or already expired",
                details={"handoff_id": handoff_id, "reason": "unknown_handoff"},
            )
        if terminal(handoff.state):
            if self._expired(handoff):
                raise self._result_expired(handoff)
            if handoff.state is HandoffState.COMPLETED and handoff.result is not None:
                self._event("attached", handoff)
                return handoff.result
            await self._ensure_snapshot(handoff)
            raise self._terminal_error(handoff)
        if not wait:
            return self.waiting_payload(handoff)
        self._event("attached", handoff)
        return await self._wait(handoff)

    async def return_control(
        self,
        resume_token: str,
        *,
        note: str = "",
        checklist: object = None,
    ) -> dict[str, object]:
        handoff = self._by_resume_token(resume_token)
        if handoff is None:
            raise self._token_invalid()
        if handoff.state is HandoffState.COMPLETED:
            raise self._token_invalid()
        if terminal(handoff.state):
            await self._raise_terminal(handoff)
        now = self._clock.now_ms()
        if now >= handoff.spec.expires_ms:
            self._claim(handoff)
            self._finish(handoff, HandoffState.TIMEOUT)
            await self._raise_terminal(handoff)
        note_value = _note(note)
        checked_value = _checked(checklist, handoff.spec.checklist)
        if not self._claim(handoff):
            raise self._token_invalid()
        handoff.note = note_value
        handoff.checked = checked_value
        return await self._complete(handoff, now)

    async def _raise_terminal(self, handoff: _Handoff) -> None:
        if self._expired(handoff):
            raise self._result_expired(handoff)
        await self._ensure_snapshot(handoff)
        raise self._terminal_error(handoff)

    async def _complete(self, handoff: _Handoff, now: int) -> dict[str, object]:
        try:
            session = self._session(handoff)
            checkpoint = await self._checkpoints.force(
                session,
                reason="handoff",
                now_ms=now,
                consistent=session.in_flight == 0,
            )
            handoff.checkpoint_seq = checkpoint.seq
            handoff.consistent = checkpoint.consistent
            await self._ensure_snapshot(handoff)
            payload = completed_payload(
                handoff_id=handoff.spec.handoff_id,
                session_id=handoff.spec.session_id,
                tab_id=handoff.spec.tab_id,
                reason=handoff.spec.reason,
                transport=handoff.spec.transport,
                duration_ms=max(0, now - handoff.spec.created_ms),
                checkpoint_seq=checkpoint.seq,
                consistent=checkpoint.consistent,
                note=handoff.note,
                checklist=handoff.spec.checklist,
                checked=handoff.checked,
                snapshot=handoff.snapshot or snapshot_payload(None),
                navigation=handoff.navigation,
                diff=handoff.diff or diff_payload(handoff.before, None),
            )
            self._sessions.unpause(handoff.spec.session_id, now_ms=now)
            self._finish(handoff, HandoffState.COMPLETED, result=payload)
            self._event("returned", handoff)
            self._audit_event("handoff_return", handoff, "completed")
            return payload
        except PageHandError as exc:
            handoff.last_error = exc.code.value
            self._finish(handoff, HandoffState.FAILED)
            raise self._failed(handoff, exc) from exc
        except BaseException:
            handoff.last_error = "cancelled_during_return"
            self._finish(handoff, HandoffState.FAILED)
            raise

    async def _wait(self, handoff: _Handoff) -> dict[str, object]:
        try:
            signal = await asyncio.shield(handoff.future)
        except asyncio.CancelledError:
            if active(handoff.state):
                self.mark_detached(handoff.spec.handoff_id)
            raise
        if signal is HandoffState.COMPLETED:
            if handoff.result is not None:
                return handoff.result
            raise self._failed(handoff, None)
        await self._ensure_snapshot(handoff)
        raise self._terminal_error(handoff)

    async def _ensure_snapshot(self, handoff: _Handoff) -> None:
        if handoff.snapshot is not None:
            return
        session = self._peek(handoff.spec.session_id)
        if session is None:
            handoff.snapshot = snapshot_payload(None, "session_closed")
            handoff.diff = diff_payload(handoff.before, None)
            return
        try:
            model = await self._snapshots.observe(session, refresh=True)
        except PageHandError as exc:
            handoff.snapshot = snapshot_payload(None, exc.code.value)
            handoff.diff = diff_payload(handoff.before, None)
            return
        handoff.snapshot = snapshot_payload(model)
        handoff.navigation = navigation_payload(model.navigation)
        handoff.diff = diff_payload(handoff.before, model)

    def _by_resume_token(self, token: str) -> _Handoff | None:
        if not token:
            return None
        handoff_id = self._resume_tokens.get(self._tokens.digest(token))
        return None if handoff_id is None else self._handoffs.get(handoff_id)


__all__ = ["HandoffReturnMixin"]
