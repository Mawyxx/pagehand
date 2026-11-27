"""Handoff administration — status/events, bounded metadata and shutdown.

Why a mixin: the coordinator owns the FSM and tokens; diagnostics, audit
metadata and teardown are a cohesive concern that must read the same state
without becoming a second owner. No note content or token ever leaves here.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from typing import TYPE_CHECKING

from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.domain.handoff import HandoffState, active, terminal
from pagehand.ports.clock import Clock
from pagehand.ports.timer import Timer

if TYPE_CHECKING:
    from pagehand.application.handoff_support import _Handoff


class HandoffAdminMixin:
    _handoffs: dict[str, _Handoff]
    _active_by_session: dict[str, str]
    _last_by_session: dict[str, str]
    _events: deque[dict[str, object]]
    _clock: Clock
    _audit: AuditLog | None
    _timer: Timer
    _find: Callable[[str | None], _Handoff | None]
    _find_for_session: Callable[[str | None], _Handoff | None]
    _claim: Callable[[_Handoff], bool]
    _finish: Callable[..., None]
    _expired: Callable[[_Handoff], bool]

    def status(
        self, *, handoff_id: str | None = None, session_id: str | None = None
    ) -> dict[str, object]:
        handoff = self._find(handoff_id) or self._find_for_session(session_id)
        if handoff is None:
            return {"state": "idle"}
        now = self._clock.now_ms()
        finished = terminal(handoff.state)
        expired = self._expired(handoff)
        payload: dict[str, object] = {
            "handoff_id": handoff.spec.handoff_id,
            "session_id": handoff.spec.session_id,
            "state": handoff.state.value,
            "reason": handoff.spec.reason,
            "transport": handoff.spec.transport,
            "created_ms": handoff.spec.created_ms,
            "expires_ms": handoff.spec.expires_ms,
            "remaining_ms": max(0, handoff.spec.expires_ms - now),
            "attachable": (not finished) or not expired,
            "terminal": finished,
            "checkpoint_seq": handoff.checkpoint_seq,
            "note_length": len(handoff.note),
        }
        if finished:
            payload["finished_ms"] = handoff.finished_ms
            payload["result_expires_ms"] = handoff.result_expires_ms
            payload["result_expired"] = expired
        return payload

    def events(
        self, *, handoff_id: str | None = None, session_id: str | None = None
    ) -> dict[str, object]:
        rows = list(self._events)
        if handoff_id is not None:
            rows = [row for row in rows if row.get("handoff_id") == handoff_id]
        if session_id is not None:
            rows = [row for row in rows if row.get("session_id") == session_id]
        return {"events": rows[-100:]}

    def waiting_payload(self, handoff: _Handoff) -> dict[str, object]:
        return {
            "handoff_id": handoff.spec.handoff_id,
            "session_id": handoff.spec.session_id,
            "state": handoff.state.value,
            "console_url": handoff.console_url,
            "transport": handoff.spec.transport,
            "expires_ms": handoff.spec.expires_ms,
            "result_ttl_ms": handoff.spec.result_ttl_ms,
        }

    def close(self) -> None:
        for handoff in list(self._handoffs.values()):
            if active(handoff.state) and self._claim(handoff):
                handoff.last_error = "server_closed"
                self._finish(handoff, HandoffState.FAILED)
            elif handoff.timer_handle is not None:
                self._timer.cancel(handoff.timer_handle)
                handoff.timer_handle = None

    def _event(self, kind: str, handoff: _Handoff) -> None:
        self._events.append(
            {
                "kind": f"handoff_{kind}",
                "handoff_id": handoff.spec.handoff_id,
                "session_id": handoff.spec.session_id,
                "reason": handoff.spec.reason,
                "at_ms": self._clock.now_ms(),
            }
        )

    def _audit_event(self, action: str, handoff: _Handoff, result: str) -> None:
        if self._audit is None:
            return
        now = self._clock.now_ms()
        self._audit.record(
            AuditRecord(
                seq=0,
                tool="page_handoff",
                action=action,
                session_id=handoff.spec.session_id,
                element_id=None,
                snapshot_id=None,
                duration_ms=max(0, now - handoff.spec.created_ms),
                result=(
                    f"{result}:{handoff.spec.handoff_id}:{handoff.spec.reason}:"
                    f"{handoff.spec.transport}:note_len:{len(handoff.note)}:"
                    f"seq:{handoff.checkpoint_seq}"
                ),
            )
        )


__all__ = ["HandoffAdminMixin"]
