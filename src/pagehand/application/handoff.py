"""Handoff coordinator — the single owner of pause/handoff/resume (M3-S4).

Why: a human handoff is one blocking call that must resolve exactly once, keep
the session paused on every non-completed terminal state, and never let a page
forge the return. This module owns request/open; return and terminal races live
in cohesive mixins over the same record.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Mapping

from pagehand.application.audit import AuditLog
from pagehand.application.checkpoint import CheckpointService
from pagehand.application.handoff_admin import HandoffAdminMixin
from pagehand.application.handoff_ops import HandoffOpsMixin
from pagehand.application.handoff_return import HandoffReturnMixin
from pagehand.application.handoff_support import (
    HandoffSupportMixin,
    _Handoff,
    _opt_bool,
    _opt_int,
    _opt_str,
    reject_unknown_handoff_args,
)
from pagehand.application.leases import LeaseRegistry
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.snapshot import SnapshotService
from pagehand.domain.checkpoint import SessionPhase
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.handoff import (
    HandoffPolicy,
    HandoffSpec,
    HandoffState,
    active,
    token_is_fragment_only,
)
from pagehand.ports.clock import Clock
from pagehand.ports.handoff import HandoffConsole
from pagehand.ports.ids import IdGenerator
from pagehand.ports.timer import Timer
from pagehand.ports.tokens import TokenSource


class HandoffCoordinator(
    HandoffReturnMixin,
    HandoffOpsMixin,
    HandoffAdminMixin,
    HandoffSupportMixin,
):
    def __init__(
        self,
        sessions: SessionRegistry,
        snapshots: SnapshotService,
        checkpoints: CheckpointService,
        leases: LeaseRegistry,
        clock: Clock,
        ids: IdGenerator,
        tokens: TokenSource,
        console: HandoffConsole,
        timer: Timer,
        *,
        policy: HandoffPolicy | None = None,
        audit: AuditLog | None = None,
        autonomy: str = "full",
        allow_remote: bool = False,
    ) -> None:
        self._sessions = sessions
        self._snapshots = snapshots
        self._checkpoints = checkpoints
        self._leases = leases
        self._clock = clock
        self._ids = ids
        self._tokens = tokens
        self._console = console
        self._timer = timer
        self._policy = policy or HandoffPolicy()
        self._audit = audit
        self._autonomy = autonomy
        self._allow_remote = allow_remote
        self._handoffs: dict[str, _Handoff] = {}
        self._active_by_session: dict[str, str] = {}
        self._last_by_session: dict[str, str] = {}
        self._resume_tokens: dict[str, str] = {}
        self._handoff_tokens: dict[str, str] = {}
        self._events: deque[dict[str, object]] = deque(maxlen=200)

    async def handle(self, action: str, args: Mapping[str, object]) -> dict[str, object]:
        reject_unknown_handoff_args(args)
        if action == "request":
            return await self.request(
                session_id=str(args.get("session_id") or ""),
                reason=_opt_str(args, "reason"),
                instructions=_opt_str(args, "instructions"),
                checklist=args.get("checklist"),
                timeout_ms=_opt_int(args, "timeout_ms"),
                result_ttl_ms=_opt_int(args, "result_ttl_ms"),
                transport=_opt_str(args, "transport"),
                wait=_opt_bool(args, "wait", True),
                attach=_opt_bool(args, "attach", False),
            )
        if action == "attach":
            return await self.attach(
                _opt_str(args, "handoff_id"), wait=_opt_bool(args, "wait", True)
            )
        if action == "status":
            return self.status(
                handoff_id=_opt_str(args, "handoff_id"),
                session_id=_opt_str(args, "session_id"),
            )
        if action == "cancel":
            return await self.cancel(
                handoff_id=_opt_str(args, "handoff_id"),
                session_id=_opt_str(args, "session_id"),
            )
        if action == "events":
            return self.events(
                handoff_id=_opt_str(args, "handoff_id"),
                session_id=_opt_str(args, "session_id"),
            )
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "unknown handoff action",
            details={
                "tool": "page_handoff",
                "action": action,
                "allowed": ["request", "attach", "status", "cancel", "events"],
            },
        )

    async def request(
        self,
        *,
        session_id: str,
        reason: str | None = None,
        instructions: str | None = None,
        checklist: object = None,
        timeout_ms: int | None = None,
        result_ttl_ms: int | None = None,
        transport: str | None = None,
        wait: bool = True,
        attach: bool = False,
    ) -> dict[str, object]:
        if self._autonomy == "full":
            raise PageHandError(
                ErrorCode.HANDOFF_DISABLED,
                "handoff is disabled in autonomy=full",
                details={"autonomy": self._autonomy, "hint": "use assisted/supervised"},
            )
        if not session_id:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "handoff request requires session_id",
                details={"param": "session_id"},
            )
        existing = self._active_by_session.get(session_id)
        if existing is not None and active(self._handoffs[existing].state):
            if attach:
                return await self.attach(existing, wait=wait)
            raise PageHandError(
                ErrorCode.HANDOFF_BUSY,
                "a handoff is already active for this session",
                details={
                    "session_id": session_id,
                    "handoff_id": existing,
                    "attachable": True,
                },
            )
        chosen_reason = self._policy.reason(reason)
        chosen_transport = self._policy.transport(transport, allow_remote=self._allow_remote)
        session = self._request_session(session_id)
        spec = self._spec(
            session,
            chosen_reason,
            self._policy.instructions(instructions),
            self._policy.checklist(checklist),
            self._policy.timeout(timeout_ms),
            self._policy.result_ttl(result_ttl_ms),
            chosen_transport,
        )
        handoff, lease_id, was_paused = self._open(session, spec)
        try:
            opened = self._console.open(
                spec,
                handoff_token=handoff.raw_handoff_token,
                resume_token=handoff.raw_resume_token,
            )
            if not token_is_fragment_only(opened.console_url, handoff.raw_handoff_token):
                raise PageHandError(
                    ErrorCode.HANDOFF_DENIED,
                    "console URL must carry the one-time token in its fragment",
                    details={"reason": "token_not_in_fragment"},
                )
        except BaseException:
            self._abort_open(handoff, lease_id, was_paused)
            raise
        handoff.console_url = opened.console_url
        handoff.raw_handoff_token = ""
        handoff.raw_resume_token = ""
        handoff.timer_handle = self._timer.schedule(
            spec.timeout_ms, lambda: self._on_timeout(spec.handoff_id)
        )
        self._event("requested", handoff)
        self._event("started", handoff)
        self._audit_event("handoff_request", handoff, "waiting_human")
        if wait:
            return await self._wait(handoff)
        return self.waiting_payload(handoff)

    def _open(self, session: Session, spec: HandoffSpec) -> tuple[_Handoff, str, bool]:
        was_paused = session.phase() is SessionPhase.PAUSED
        lease = self._leases.acquire(
            session_id=session.session_id, owner_id=session.owner_id, mode="write"
        )
        try:
            self._leases.pin_write(session.session_id, session.owner_id)
            handoff_token = self._tokens.mint()
            resume_token = self._tokens.mint()
            handoff = _Handoff(
                spec=spec,
                owner_id=session.owner_id,
                state=HandoffState.WAITING_HUMAN,
                handoff_digest=self._tokens.digest(handoff_token),
                resume_digest=self._tokens.digest(resume_token),
                future=asyncio.get_running_loop().create_future(),
                before=self._snapshots.last_model_for(session),
                raw_handoff_token=handoff_token,
                raw_resume_token=resume_token,
            )
            self._sessions.pause(spec.session_id, handoff_id=spec.handoff_id)
        except BaseException:
            self._leases.unpin_write(session.session_id, session.owner_id)
            self._leases.release(lease.lease_id)
            raise
        self._handoffs[spec.handoff_id] = handoff
        self._active_by_session[spec.session_id] = spec.handoff_id
        self._last_by_session[spec.session_id] = spec.handoff_id
        self._handoff_tokens[handoff.handoff_digest] = spec.handoff_id
        self._resume_tokens[handoff.resume_digest] = spec.handoff_id
        return handoff, lease.lease_id, was_paused

    def _spec(
        self,
        session: Session,
        reason: str,
        instructions: str,
        checklist: tuple[str, ...],
        timeout_ms: int,
        result_ttl_ms: int,
        transport: str,
    ) -> HandoffSpec:
        now = self._clock.now_ms()
        return HandoffSpec(
            handoff_id=self._ids.handoff(),
            session_id=session.session_id,
            tab_id=session.tab_id,
            reason=reason,
            transport=transport,
            instructions=instructions,
            checklist=checklist,
            timeout_ms=timeout_ms,
            result_ttl_ms=result_ttl_ms,
            created_ms=now,
            expires_ms=now + timeout_ms,
        )

    def _request_session(self, session_id: str) -> Session:
        session = self._sessions.peek(session_id)
        if session.phase() in {SessionPhase.CLOSED, SessionPhase.EXPIRED}:
            raise PageHandError(
                ErrorCode.SESSION_NOT_FOUND,
                "session is closed or expired",
                details={"session_id": session_id, "state": session.state},
            )
        return session


__all__ = ["HandoffCoordinator"]
