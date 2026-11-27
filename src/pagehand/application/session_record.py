"""Live session record — the mutable facts one open session owns.

Why separate from the registry: the record (state, phase transitions, trace
journal pointer) changes for a different reason than the registry's lifecycle
fan-out, binders and admin queries; ``session.py`` re-exports this name so the
public import path is unchanged (A11).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pagehand.domain.checkpoint import SessionEvent, SessionPhase, advance
from pagehand.domain.redact import redact_url
from pagehand.domain.trace import TraceJournal
from pagehand.ports.browser import PageHandle


@dataclass(slots=True)
class Session:
    session_id: str
    profile_id: str
    owner_id: str
    page: PageHandle
    tab_id: str
    created_ms: int
    last_seen_ms: int
    profile_name: str = ""
    state: str = SessionPhase.ACTIVE.value
    trace: TraceJournal = field(default_factory=TraceJournal)
    navigation_id: str = ""
    network_seq: int = 0
    context_mode: str = "ephemeral"
    checkpoint_seq: int = 0
    last_checkpoint_ms: int = 0
    actions_since_checkpoint: int = 0
    last_url: str = ""
    tabs: tuple[str, ...] = ()
    auth_epoch: int = 0
    pinned_until_ms: int = 0
    max_lifetime_ms: int = 0
    in_flight: int = 0
    handoff_id: str = ""
    hydrated: bool = False
    home_dir: str = ""
    download_epoch: int = 0

    def phase(self) -> SessionPhase:
        return SessionPhase(self.state)

    def touch(self, now_ms: int) -> None:
        self.last_seen_ms = now_ms
        if self.phase() is SessionPhase.IDLE:
            self.state = advance(SessionPhase.IDLE, SessionEvent.TOUCH).value

    def note_action(self, now_ms: int) -> None:
        self.touch(now_ms)
        self.actions_since_checkpoint += 1

    def transition(self, event: SessionEvent, now_ms: int) -> SessionPhase:
        target = advance(self.phase(), event)
        self.state = target.value
        self.last_seen_ms = now_ms
        return target

    def info(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "session_id": self.session_id,
            "profile_id": self.profile_id,
            "owner_id": self.owner_id,
            "tab_id": self.tab_id,
            "state": self.state,
            "url": redact_url(self.page.url),
            "created_ms": self.created_ms,
            "last_seen_ms": self.last_seen_ms,
            "trace_seq": self.trace.seq,
            "context_mode": self.context_mode,
            "checkpoint_seq": self.checkpoint_seq,
            "last_checkpoint_ms": self.last_checkpoint_ms,
            "actions_since_checkpoint": self.actions_since_checkpoint,
            "pinned_until_ms": self.pinned_until_ms,
            "in_flight": self.in_flight,
        }
        if self.profile_name:
            payload["profile_name"] = self.profile_name
        if self.handoff_id:
            payload["handoff_id"] = self.handoff_id
        return payload


__all__ = ["Session"]
