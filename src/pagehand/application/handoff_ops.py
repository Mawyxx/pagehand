"""Handoff terminal transitions — claim once, finish once, pin once.

Why: timeout, abort, cancel and failure all race with the human return. A
synchronous `_claim` (no await) makes exactly one path win; `_finish` is the
only place a terminal state, result TTL and future resolution are written.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from pagehand.application.handoff_support import _Handoff
from pagehand.domain.errors import PageHandError
from pagehand.domain.handoff import HandoffState, active, terminal

if TYPE_CHECKING:
    from pagehand.application.leases import LeaseRegistry
    from pagehand.ports.clock import Clock
    from pagehand.ports.timer import Timer
    from pagehand.ports.tokens import TokenSource

MAX_TERMINAL_HANDOFFS = 128


class HandoffOpsMixin:
    _handoffs: dict[str, _Handoff]
    _active_by_session: dict[str, str]
    _last_by_session: dict[str, str]
    _resume_tokens: dict[str, str]
    _handoff_tokens: dict[str, str]
    _leases: LeaseRegistry
    _clock: Clock
    _timer: Timer
    _tokens: TokenSource
    _find: Callable[[str | None], _Handoff | None]
    _find_for_session: Callable[[str | None], _Handoff | None]
    _event: Callable[[str, _Handoff], None]
    _audit_event: Callable[[str, _Handoff, str], None]
    _token_invalid: Callable[[], PageHandError]

    async def cancel(
        self, *, handoff_id: str | None = None, session_id: str | None = None
    ) -> dict[str, object]:
        handoff = self._find(handoff_id) or self._find_for_session(session_id)
        if handoff is None:
            return {"cancelled": False, "state": "idle"}
        if not active(handoff.state):
            return {
                "cancelled": False,
                "handoff_id": handoff.spec.handoff_id,
                "state": handoff.state.value,
            }
        if self._claim(handoff):
            self._finish(handoff, HandoffState.CANCELLED)
            return {
                "cancelled": True,
                "handoff_id": handoff.spec.handoff_id,
                "state": handoff.state.value,
                "session_id": handoff.spec.session_id,
            }
        return {
            "cancelled": False,
            "handoff_id": handoff.spec.handoff_id,
            "state": handoff.state.value,
            "session_id": handoff.spec.session_id,
        }

    async def abort(self, handoff_id: str, *, resume_token: str | None = None) -> dict[str, object]:
        handoff = self._find(handoff_id)
        if handoff is None:
            raise self._token_invalid()
        if resume_token is not None and not self._tokens.matches(
            resume_token, handoff.resume_digest
        ):
            raise self._token_invalid()
        if active(handoff.state) and self._claim(handoff):
            self._finish(handoff, HandoffState.ABORTED)
            return {"aborted": True, "handoff_id": handoff_id, "state": "aborted"}
        return {"aborted": False, "handoff_id": handoff_id, "state": handoff.state.value}

    async def fail(self, handoff_id: str, reason: str) -> dict[str, object]:
        handoff = self._find(handoff_id)
        if handoff is None:
            raise self._token_invalid()
        if active(handoff.state) and self._claim(handoff):
            handoff.last_error = reason[:120]
            self._finish(handoff, HandoffState.FAILED)
            return {"failed": True, "handoff_id": handoff_id, "state": "failed"}
        return {"failed": False, "handoff_id": handoff_id, "state": handoff.state.value}

    def authorize_console(self, handoff_id: str, token: str) -> dict[str, object]:
        handoff = self._find(handoff_id)
        if handoff is None or handoff.handoff_used or not active(handoff.state):
            raise self._token_invalid()
        if not self._tokens.matches(token, handoff.handoff_digest):
            raise self._token_invalid()
        handoff.handoff_used = True
        handoff.connected = True
        return {"handoff_id": handoff_id, "authorized": True, "state": handoff.state.value}

    async def expire(self, now_ms: int | None = None) -> list[str]:
        now = self._clock.now_ms() if now_ms is None else now_ms
        expired: list[str] = []
        for handoff in list(self._handoffs.values()):
            if not active(handoff.state) or handoff.claimed:
                continue
            if now >= handoff.spec.expires_ms and self._claim(handoff):
                self._finish(handoff, HandoffState.TIMEOUT)
                expired.append(handoff.spec.handoff_id)
        self._evict(now)
        return expired

    def _evict(self, now: int) -> list[str]:
        """Terminal handoffs die at result TTL; the registry stays bounded."""
        dropped: list[str] = []
        for handoff in list(self._handoffs.values()):
            if (
                terminal(handoff.state)
                and handoff.result_expires_ms
                and now > handoff.result_expires_ms
            ):
                dropped.append(self._drop(handoff))
        terminal_rows = sorted(
            (handoff for handoff in self._handoffs.values() if terminal(handoff.state)),
            key=lambda handoff: handoff.finished_ms,
        )
        overflow = max(0, len(terminal_rows) - MAX_TERMINAL_HANDOFFS)
        for handoff in terminal_rows[:overflow]:
            dropped.append(self._drop(handoff))
        return dropped

    def _drop(self, handoff: _Handoff) -> str:
        handoff_id = handoff.spec.handoff_id
        self._handoffs.pop(handoff_id, None)
        self._resume_tokens.pop(handoff.resume_digest, None)
        self._handoff_tokens.pop(handoff.handoff_digest, None)
        if self._active_by_session.get(handoff.spec.session_id) == handoff_id:
            self._active_by_session.pop(handoff.spec.session_id, None)
        if self._last_by_session.get(handoff.spec.session_id) == handoff_id:
            self._last_by_session.pop(handoff.spec.session_id, None)
        return handoff_id

    def mark_detached(self, handoff_id: str) -> dict[str, object]:
        handoff = self._find(handoff_id)
        if handoff is None:
            raise self._token_invalid()
        if active(handoff.state) and not handoff.claimed:
            handoff.state = HandoffState.DETACHED
            self._event("detached", handoff)
        return {"handoff_id": handoff_id, "state": handoff.state.value}

    def _on_timeout(self, handoff_id: str) -> None:
        handoff = self._find(handoff_id)
        if handoff is None or not active(handoff.state) or handoff.claimed:
            return
        now = self._clock.now_ms()
        remaining = handoff.spec.expires_ms - now
        if remaining > 0:
            handoff.timer_handle = self._timer.schedule(
                remaining, lambda: self._on_timeout(handoff_id)
            )
            return
        self._claim(handoff)
        self._finish(handoff, HandoffState.TIMEOUT)

    def _claim(self, handoff: _Handoff) -> bool:
        if handoff.claimed or terminal(handoff.state):
            return False
        handoff.claimed = True
        self._cancel_timer(handoff)
        return True

    def _finish(
        self,
        handoff: _Handoff,
        state: HandoffState,
        *,
        result: dict[str, object] | None = None,
    ) -> None:
        now = self._clock.now_ms()
        handoff.state = state
        handoff.finished_ms = now
        handoff.result_expires_ms = now + handoff.spec.result_ttl_ms
        if result is not None:
            handoff.result = result
        self._cancel_timer(handoff)
        self._leases.unpin_write(handoff.spec.session_id, handoff.owner_id)
        self._active_by_session.pop(handoff.spec.session_id, None)
        if state is HandoffState.COMPLETED:
            self._resume_tokens.pop(handoff.resume_digest, None)
        self._event(state.value, handoff)
        self._audit_event(f"handoff_{state.value}", handoff, state.value)
        if not handoff.future.done():
            handoff.future.set_result(state)

    def _cancel_timer(self, handoff: _Handoff) -> None:
        if handoff.timer_handle is not None:
            self._timer.cancel(handoff.timer_handle)
            handoff.timer_handle = None


__all__ = ["HandoffOpsMixin"]
