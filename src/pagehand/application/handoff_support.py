"""Handoff support — internal record, argument bounds and shared lookups.

Why: the coordinator, the return path and terminal transitions all need the
same record and the same cleanup/error builders. Keeping them here prevents a
second definition of the result TTL, paused recovery or token errors.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.handoff import HandoffSpec, HandoffState, error_for
from pagehand.domain.model import PageModel

if TYPE_CHECKING:
    from pagehand.application.checkpoint import CheckpointService
    from pagehand.application.leases import LeaseRegistry
    from pagehand.application.session import Session, SessionRegistry
    from pagehand.ports.clock import Clock
    from pagehand.ports.ids import IdGenerator

MAX_NOTE = 2_000
_HANDOFF_ARGS = frozenset(
    {
        "action",
        "session_id",
        "handoff_id",
        "reason",
        "instructions",
        "checklist",
        "timeout_ms",
        "result_ttl_ms",
        "transport",
        "wait",
        "attach",
    }
)


def reject_unknown_handoff_args(args: Mapping[str, object]) -> None:
    unknown = sorted(str(key) for key in args if key not in _HANDOFF_ARGS)
    if unknown:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "unknown handoff argument",
            details={"tool": "page_handoff", "unknown": unknown},
        )


@dataclass(slots=True)
class _Handoff:
    spec: HandoffSpec
    owner_id: str
    state: HandoffState
    handoff_digest: str
    resume_digest: str
    future: asyncio.Future[HandoffState]
    connected: bool = False
    handoff_used: bool = False
    claimed: bool = False
    raw_handoff_token: str = ""
    raw_resume_token: str = ""
    console_url: str = ""
    note: str = ""
    checked: tuple[bool, ...] = ()
    before: PageModel | None = None
    snapshot: dict[str, object] | None = None
    navigation: dict[str, object] | None = None
    diff: dict[str, object] | None = None
    checkpoint_seq: int = 0
    consistent: bool = True
    result: dict[str, object] | None = None
    result_expires_ms: int = 0
    finished_ms: int = 0
    last_error: str = ""
    timer_handle: object = field(default=None)


class HandoffSupportMixin:
    """Shared state accessors and error builders; no transition logic."""

    _handoffs: dict[str, _Handoff]
    _active_by_session: dict[str, str]
    _last_by_session: dict[str, str]
    _resume_tokens: dict[str, str]
    _handoff_tokens: dict[str, str]
    _sessions: SessionRegistry
    _checkpoints: CheckpointService
    _leases: LeaseRegistry
    _clock: Clock
    _ids: IdGenerator
    _event: Callable[[str, _Handoff], None]

    def _find(self, handoff_id: str | None) -> _Handoff | None:
        return None if not handoff_id else self._handoffs.get(handoff_id)

    def _find_for_session(self, session_id: str | None) -> _Handoff | None:
        if not session_id:
            return None
        handoff_id = self._active_by_session.get(session_id) or self._last_by_session.get(
            session_id
        )
        return self._find(handoff_id)

    def _peek(self, session_id: str) -> Session | None:
        try:
            return self._sessions.peek(session_id)
        except PageHandError as exc:
            if exc.code is ErrorCode.SESSION_NOT_FOUND:
                return None
            raise

    def _session(self, handoff: _Handoff) -> Session:
        return self._sessions.peek(handoff.spec.session_id)

    def _expired(self, handoff: _Handoff) -> bool:
        now = self._clock.now_ms()
        return bool(handoff.result_expires_ms) and now > handoff.result_expires_ms

    def _result_expired(self, handoff: _Handoff) -> PageHandError:
        self._event("result_expired", handoff)
        return PageHandError(
            ErrorCode.HANDOFF_RESULT_EXPIRED,
            "handoff result expired; the session stays paused",
            details={
                "handoff_id": handoff.spec.handoff_id,
                "session_id": handoff.spec.session_id,
                "state": "paused",
            },
        )

    def _token_invalid(self) -> PageHandError:
        return PageHandError(
            ErrorCode.HANDOFF_TOKEN_INVALID,
            "handoff token is wrong, reused or expired",
        )

    def _failed(self, handoff: _Handoff, cause: PageHandError | None) -> PageHandError:
        details: dict[str, object] = {
            "handoff_id": handoff.spec.handoff_id,
            "session_id": handoff.spec.session_id,
            "state": "paused",
        }
        if cause is not None:
            details["cause"] = cause.code.value
        if handoff.last_error:
            details["reason"] = handoff.last_error
        return PageHandError(ErrorCode.HANDOFF_FAILED, "handoff failed", details=details)

    def _terminal_error(self, handoff: _Handoff) -> PageHandError:
        base = error_for(handoff.state) or PageHandError(ErrorCode.HANDOFF_FAILED, "handoff failed")
        details: dict[str, object] = {
            "handoff_id": handoff.spec.handoff_id,
            "session_id": handoff.spec.session_id,
            "state": "paused",
            "duration_ms": max(0, handoff.finished_ms - handoff.spec.created_ms),
            "checkpoint_seq": handoff.checkpoint_seq,
            "snapshot": handoff.snapshot,
            "navigation": handoff.navigation,
            "diff": handoff.diff,
        }
        if handoff.last_error:
            details["reason"] = handoff.last_error
        return PageHandError(base.code, base.message, details=details)

    def _abort_open(self, handoff: _Handoff, lease_id: str, was_paused: bool) -> None:
        handoff.claimed = True
        self._handoffs.pop(handoff.spec.handoff_id, None)
        self._active_by_session.pop(handoff.spec.session_id, None)
        self._resume_tokens.pop(handoff.resume_digest, None)
        self._handoff_tokens.pop(handoff.handoff_digest, None)
        self._leases.unpin_write(handoff.spec.session_id, handoff.owner_id)
        self._leases.release(lease_id)
        if not was_paused:
            self._sessions.unpause(handoff.spec.session_id)


def _opt_str(args: Mapping[str, object], key: str) -> str | None:
    value = args.get(key)
    return value if isinstance(value, str) and value else None


def _opt_int(args: Mapping[str, object], key: str) -> int | None:
    value = args.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID, f"{key} must be an integer", details={"param": key}
        )
    return value


def _opt_bool(args: Mapping[str, object], key: str, default: bool) -> bool:
    value = args.get(key)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID, f"{key} must be a boolean", details={"param": key}
        )
    return value


def _note(value: object) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > MAX_NOTE:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "human note is too long",
            details={"param": "note", "max": MAX_NOTE},
        )
    return value


def _checked(value: object, items: tuple[str, ...]) -> tuple[bool, ...]:
    if value is None:
        return tuple(False for _ in items)
    if not isinstance(value, list | tuple) or len(value) != len(items):
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "checklist state must match the requested checklist",
            details={"param": "checklist"},
        )
    return tuple(bool(item) for item in value)


__all__ = [
    "MAX_NOTE",
    "_Handoff",
    "_checked",
    "_note",
    "_opt_bool",
    "_opt_int",
    "_opt_str",
]
