"""Download audit and event writer — one value-free owner for the lifecycle sinks.

Why: a download record carries an attacker-chosen filename and a URL that can
hold a token. Those are agent-visible data (ADR 0060), but they must never reach
audit, trace or evidence. This module is the only place a download transition is
written, so the value boundary is enforced by the function signature: the audit
row can carry an id, a state, a reason class, a count and a byte total — never a
name, a URL or content (T-1046). The ``suggested_filename`` parameter exists solely
for the agent-visible event and is never forwarded to the audit sink.
"""

from __future__ import annotations

from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.application.events import EventService
from pagehand.application.session import Session
from pagehand.domain.download import bounded_reason
from pagehand.domain.download_state import DownloadState

TOOL = "page_capture"
ACTION = "download"


class DownloadAudit:
    """The single writer of ``page_capture`` lifecycle audit rows and events."""

    def __init__(self, audit: AuditLog | None = None, events: EventService | None = None) -> None:
        self._audit = audit
        self._events = events

    def note(
        self,
        session_id: str,
        *,
        download_id: str,
        state: DownloadState | str,
        bytes: int | None = None,
        reason: str | None = None,
        count: int = 1,
        result: str = "ok",
    ) -> None:
        """One audit row for one real transition; the reason is a bounded class."""
        if self._audit is None:
            return
        self._audit.record(
            AuditRecord(
                seq=0,
                tool=TOOL,
                action=ACTION,
                session_id=session_id,
                element_id=None,
                snapshot_id=None,
                duration_ms=0,
                result=result,
                target_id=download_id,
                count=count,
                mode=_state_value(state),
                scope=bounded_reason(reason) if reason is not None else None,
                bytes=bytes,
            )
        )

    def notify(
        self,
        session: Session,
        *,
        download_id: str,
        state: DownloadState | str,
        bytes: int | None,
        suggested_filename: str,
    ) -> None:
        """Event only; the event owner drops every non-terminal state."""
        if self._events is None:
            return
        self._events.record_download(
            session,
            download_id=download_id,
            state=_state_value(state),
            bytes=bytes,
            suggested_filename=suggested_filename,
        )

    def transition(
        self,
        session: Session,
        *,
        download_id: str,
        state: DownloadState | str,
        bytes: int | None = None,
        reason: str | None = None,
        count: int = 1,
        result: str = "ok",
        suggested_filename: str = "",
    ) -> None:
        """Audit row plus the terminal event for the same transition."""
        self.note(
            session.session_id,
            download_id=download_id,
            state=state,
            bytes=bytes,
            reason=reason,
            count=count,
            result=result,
        )
        self.notify(
            session,
            download_id=download_id,
            state=state,
            bytes=bytes,
            suggested_filename=suggested_filename,
        )


def _state_value(state: DownloadState | str) -> str:
    return state.value if isinstance(state, DownloadState) else state


__all__ = ["ACTION", "TOOL", "DownloadAudit"]
