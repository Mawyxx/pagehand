"""Metadata-only audit rows for network mutations (A19/ADR 0060).

The row carries the tool, action, session id, target id and a count. Header,
URL, body and frame values are never parameters of this function, so a caller
cannot leak them into the audit sink by accident.
"""

from __future__ import annotations

from pagehand.application.audit import AuditLog, AuditRecord


def audit_network_clear(
    audit: AuditLog | None,
    *,
    session_id: str,
    tab_id: str,
    count: int,
) -> None:
    if audit is None:
        return
    audit.record(
        AuditRecord(
            seq=0,
            tool="page_net",
            action="clear",
            session_id=session_id,
            element_id=None,
            snapshot_id=None,
            duration_ms=0,
            result="ok",
            target_id=tab_id,
            count=count,
        )
    )


__all__ = ["audit_network_clear"]
