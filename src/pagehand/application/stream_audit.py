"""Stream write audit — one metadata-only row per accepted ``page_ws`` write.

Split out of ``application.streams`` (A11). The row carries ids, byte counts,
opcodes and close codes only: never a frame payload and never a close reason
text (A19/ADR 0060). A refused or unavailable transmit writes nothing here,
because the service calls this only after the wire accepted the write.
"""

from __future__ import annotations

from pagehand.application.audit import AuditLog, AuditRecord


class StreamAudit:
    """The single writer of ``page_ws`` send/close audit rows."""

    def __init__(self, audit: AuditLog | None) -> None:
        self._audit = audit

    def write(
        self,
        session_id: str,
        action: str,
        connection_id: str,
        *,
        mode: str | None = None,
        count: int | None = None,
        code: int | None = None,
        reason_chars: int | None = None,
    ) -> None:
        if self._audit is None:
            return
        self._audit.record(
            AuditRecord(
                seq=0,
                tool="page_ws",
                action=action,
                session_id=session_id,
                element_id=None,
                snapshot_id=None,
                duration_ms=0,
                result="ok",
                target_id=connection_id,
                count=count,
                mode=mode,
                code=code,
                reason_chars=reason_chars,
            )
        )


__all__ = ["StreamAudit"]
