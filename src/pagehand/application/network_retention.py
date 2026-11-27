"""Network retention — the one owner of purge and explicit deletion (A63).

Three disk stores belong to the network slice: exported HAR/NDJSON, spilled
body artifacts and the durable NDJSON mirror. This owner applies one retention
policy to all three (age + byte cap), deletes one export or one session on
request, and writes metadata-only audit rows (ids, counts, sizes — never a
header, URL or body value; ADR 0060).
"""

from __future__ import annotations

from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.application.network_export import NetworkExport
from pagehand.application.session import SessionRegistry
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.network_retention import (
    PurgeReport,
    check_retention_days,
    retention_ms,
)
from pagehand.ports.clock import Clock
from pagehand.ports.network import BodyStore, NetworkRecorder
from pagehand.ports.network_export import NetworkExportSink
from pagehand.ports.recording import RecordingSupervisor


class NetworkRetention:
    """Purge by policy, delete by id/session, audit without values."""

    def __init__(
        self,
        recorder: NetworkRecorder,
        sessions: SessionRegistry,
        *,
        sink: NetworkExportSink,
        export: NetworkExport,
        bodies: BodyStore,
        clock: Clock,
        audit: AuditLog | None = None,
        bounds: NetworkBounds | None = None,
        recording: RecordingSupervisor | None = None,
    ) -> None:
        self._recorder = recorder
        self._sessions = sessions
        self._sink = sink
        self._export = export
        self._bodies = bodies
        self._clock = clock
        self._audit = audit
        self._bounds = bounds or NetworkBounds()
        # ADR 0069: deleting a session's segment changes the recovered in-flight
        # set, so the marker must be recounted (F-015) — never a stale list.
        self._recording = recording

    def policy_ms(self) -> int:
        days = check_retention_days(
            self._bounds.retention_days,
            cap_days=self._bounds.retention_days_cap,
        )
        return retention_ms(days, cap_days=self._bounds.retention_days_cap)

    def purge(self, *, now_ms: int | None = None) -> dict[str, object]:
        """Expire old exports/bodies/journal lines and shed overflow by cap."""
        window = self.policy_ms()
        now = self._clock.now_ms() if now_ms is None else now_ms
        exports = self._sink.purge(
            older_than_ms=window,
            now_ms=now,
            max_bytes=self._bounds.export_total_bytes_max,
        )
        bodies = self._bodies.purge(
            older_than_ms=window,
            now_ms=now,
            max_bytes=self._bounds.body_total_bytes_max,
        )
        durable = self._recorder.purge_disk(
            older_than_ms=window,
            now_ms=now,
            max_bytes=min(self._bounds.disk_bytes_max, self._bounds.disk_bytes_cap),
        )
        removed = exports.removed + bodies.removed + durable.removed
        truncated = exports.truncated or bodies.truncated or durable.truncated
        if removed:
            self._audit_row("retention", None, None, removed)
        return {
            "retention_days": self._bounds.retention_days,
            "retention_ms": window,
            "now_ms": now,
            "removed": removed,
            "truncated": truncated,
            "exports": _report(exports),
            "bodies": _report(bodies),
            "durable": _report(durable),
        }

    def delete_export(self, export_id: str, *, session_id: str | None = None) -> dict[str, object]:
        """Explicit deletion of one export leaf; a second call is a no-op."""
        deleted = self._sink.delete(export_id)
        self._audit_row("retention_delete", session_id, export_id, 1 if deleted else 0)
        return {"export_id": export_id, "deleted": deleted}

    def delete_session(self, session_id: str) -> dict[str, object]:
        """Delete one session's exports, spilled bodies, journal segment and ring."""
        session = self._sessions.get(session_id)
        names = self._export.exported_names(session.session_id)
        exports = sum(1 for name in names if self._sink.delete(name))
        self._export.forget_session(session.session_id)
        refs = self._recorder.body_refs(session.session_id)
        bodies = sum(1 for ref in refs if self._bodies.delete(ref))
        segment = self._recorder.clear_disk(session.session_id)
        cleared = self._recorder.clear(session.session_id) or 0
        if self._recording is not None:
            self._recording.recount(session.session_id)
        removed = exports + bodies + segment.removed + cleared
        self._audit_row("retention_delete", session.session_id, None, removed)
        return {
            "session_id": session.session_id,
            "deleted": removed > 0,
            "exports": exports,
            "bodies": bodies,
            "disk_removed": segment.removed,
            "disk_bytes": segment.bytes,
            "cleared": cleared,
        }

    # -- internals ---------------------------------------------------------

    def _audit_row(
        self,
        action: str,
        session_id: str | None,
        target_id: str | None,
        count: int,
    ) -> None:
        if self._audit is None:
            return
        self._audit.record(
            AuditRecord(
                seq=0,
                tool="page_net",
                action=action,
                session_id=session_id,
                element_id=None,
                snapshot_id=None,
                duration_ms=0,
                result="ok",
                target_id=target_id,
                count=count,
            )
        )


def _report(report: PurgeReport) -> dict[str, object]:
    return {"removed": report.removed, "bytes": report.bytes, "truncated": report.truncated}


__all__ = ["NetworkRetention"]
