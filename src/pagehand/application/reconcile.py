"""Dispatch reconciliation — read-only truth, never a second side effect."""

from __future__ import annotations

from pagehand.application.dispatch import COMMITTED, DispatchLedger, DispatchRecord
from pagehand.application.session import SessionRegistry
from pagehand.application.snapshot import SnapshotService
from pagehand.domain.errors import ErrorCode, PageHandError


class ReconcileService:
    def __init__(
        self,
        dispatch: DispatchLedger,
        sessions: SessionRegistry,
        snapshots: SnapshotService,
    ) -> None:
        self._dispatch = dispatch
        self._sessions = sessions
        self._snapshots = snapshots

    def handle(self, dispatch_id: str, session_id: str) -> dict[str, object]:
        if not session_id:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "page_reconcile requires session_id",
                details={"tool": "page_reconcile", "param": "session_id"},
            )
        record = self._dispatch.get(dispatch_id)
        if record is None or record.session_id != session_id:
            return {
                "outcome": "unknown",
                "dispatch_id": dispatch_id,
                "evidence": {
                    "reason": "dispatch_not_found"
                    if record is None
                    else "dispatch_session_mismatch"
                },
                "redispatched": False,
            }
        current = self._current_revision(record)
        evidence: dict[str, object] = {
            "revision_before": record.revision_before,
            "revision_after": record.revision_after,
            "current_revision": current,
            "ledger_state": record.state,
            "dispatched": record.dispatched,
            "diff": record.diff,
            "outcome": record.outcome,
        }
        return {
            "outcome": _outcome(record, current),
            "dispatch_id": dispatch_id,
            "evidence": evidence,
            "redispatched": False,
        }

    def _current_revision(self, record: DispatchRecord) -> str | None:
        if not record.session_id:
            return None
        try:
            session = self._sessions.get(record.session_id)
        except PageHandError as exc:
            if exc.code is not ErrorCode.SESSION_NOT_FOUND:
                raise
            return None
        model = self._snapshots.last_model_for(session)
        return None if model is None else model.page_revision


def _outcome(record: DispatchRecord, current: str | None) -> str:
    # Truth first: a record that never dispatched can never have been applied,
    # even if a buggy caller committed it as "ok" (M2-FIX5, ADR 0041).
    if not record.dispatched:
        return "not_applied"
    if record.state == COMMITTED and record.outcome == "ok":
        return "applied"
    changed = (
        record.revision_before is not None
        and current is not None
        and current != record.revision_before
    )
    if record.state == COMMITTED and changed and sum(record.diff.values()) > 0:
        return "applied"
    return "unknown"
