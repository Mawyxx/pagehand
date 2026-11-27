"""Per-session download state and the one transition owner.

Why separate from the save pipeline: the state (ledger, engine handles, waiters,
lock, diagnostics) and the state-change owner are shared by the sink callbacks,
the reads and the write path. Keeping them in one small module makes the lock
scope and the audit/event order explicit (A14), while the save/delete sequences
stay in their own owners (A11/K3).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from pagehand.application.download_audit import DownloadAudit
from pagehand.application.download_wait import DownloadWaiters
from pagehand.application.session import Session
from pagehand.domain.download import (
    MAX_FILELESS,
    DownloadDiagnostics,
    DownloadLedger,
    DownloadRecord,
    bounded_reason,
)
from pagehand.domain.download_state import DownloadEvent, DownloadState, advance, save_error_for
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.downloads import DownloadTransfer

# Fileless terminal states whose delete is a no-op success (nothing to unlink).
FILELESS_NOOP = frozenset(
    {
        DownloadState.BLOCKED,
        DownloadState.FAILED,
        DownloadState.CANCELED,
        DownloadState.DISCARDED,
    }
)


def new_session(
    profile_id: str,
    profile_key: str,
    context_mode: str,
    *,
    fileless_max: int = MAX_FILELESS,
) -> SessionDownloads:
    """One per-session application state: ledger, engine handles, waiters, lock."""
    return SessionDownloads(
        profile_id=profile_id,
        profile_key=profile_key,
        context_mode=context_mode,
        ledger=DownloadLedger(fileless_max),
    )


def download_not_found(download_id: str) -> PageHandError:
    """IDOR-safe lookup failure: a foreign id is indistinguishable from a missing one."""
    return PageHandError(
        ErrorCode.DOWNLOAD_NOT_FOUND,
        "download not found in this session",
        details={"download_id": download_id},
    )


def save_refused(record: DownloadRecord) -> PageHandError:
    """The one state-gate error for a save from a non-savable state (T-1031)."""
    code = save_error_for(record.state, record.reason or "")
    return PageHandError(
        code,
        "download cannot be saved in its current state",
        details={"download_id": record.download_id, "state": record.state.value},
    )


@dataclass(slots=True)
class SessionDownloads:
    """Everything one session owns; the lock is taken for claims, not for I/O."""

    profile_id: str
    profile_key: str
    context_mode: str = "ephemeral"
    ledger: DownloadLedger = field(default_factory=DownloadLedger)
    engine: dict[str, DownloadTransfer] = field(default_factory=dict)
    waiters: DownloadWaiters = field(default_factory=DownloadWaiters)
    diagnostics: DownloadDiagnostics = field(default_factory=DownloadDiagnostics)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class DownloadTransitions:
    """The one place a record changes state: FSM → audit/event → ring → waiters."""

    def __init__(self, audit: DownloadAudit) -> None:
        self._audit = audit
        # Bounded label map (state/source only) — the stand-in for a metrics sink
        # (T-1047): no download id, filename or host can become a label.
        self.counters: dict[str, int] = {}

    def count(self, label: str) -> None:
        """One bounded counter increment; callers pass a fixed vocabulary label."""
        self.counters[label] = self.counters.get(label, 0) + 1

    def move(
        self,
        session: Session,
        state: SessionDownloads,
        record: DownloadRecord,
        event: DownloadEvent,
        *,
        reason: str | None = None,
        result: str = "ok",
    ) -> DownloadRecord:
        """Advance one legal edge; the FSM refuses an illegal one before any sink."""
        record.state = advance(record.state, event)
        record.reason = bounded_reason(reason) if reason is not None else None
        state.ledger.settle(record)
        self.count(f"state:{record.state.value}")
        self._audit.transition(
            session,
            download_id=record.download_id,
            state=record.state,
            bytes=record.bytes,
            reason=record.reason,
            result=result,
            suggested_filename=record.suggested_filename,
        )
        state.waiters.settle(record)
        return record


def finalize_session(
    transitions: DownloadTransitions, session: Session, state: SessionDownloads
) -> None:
    """Session close: an unfinished record becomes terminal, a saved one survives."""
    for record in state.ledger.all():
        if record.state in {DownloadState.OBSERVED, DownloadState.IN_PROGRESS}:
            transitions.move(session, state, record, DownloadEvent.ABORT, reason="session_close")
        elif record.state is DownloadState.COMPLETED:
            transitions.move(session, state, record, DownloadEvent.DISCARD, reason="session_close")


__all__ = [
    "FILELESS_NOOP",
    "DownloadTransitions",
    "SessionDownloads",
    "download_not_found",
    "finalize_session",
    "new_session",
    "save_refused",
]
