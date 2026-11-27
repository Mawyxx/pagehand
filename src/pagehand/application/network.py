"""Network service — the thin application owner for journal reads (no MCP route).

Boundary order: session resolve → filter/bounds compile → recorder → complete
values. The session owns the network epoch; the recorder only stores records at
the seq the session allocated. Logs/audit stay metadata-only; this result path
is never redacted (ADR 0060). Clear is tab-scoped and audited; reads have no
side effects.
"""

from __future__ import annotations

from collections.abc import Mapping

from pagehand.application.audit import AuditLog
from pagehand.application.network_audit import audit_network_clear
from pagehand.application.network_health import network_health, recovery_facts
from pagehand.application.network_views import apply_body
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network_filter import CompiledFilter, compile_filter
from pagehand.domain.network_ingest import require_request_id
from pagehand.domain.network_page import (
    NetworkCursor,
    check_body_limit,
    check_body_offset,
    check_page_limit,
    require_record,
)
from pagehand.ports.network import BodyStore, NetworkRecorder
from pagehand.ports.recording import RecordingSupervisor


class NetworkService:
    def __init__(
        self,
        recorder: NetworkRecorder,
        sessions: SessionRegistry,
        *,
        bounds: NetworkBounds | None = None,
        audit: AuditLog | None = None,
        body_store: BodyStore | None = None,
        recording: RecordingSupervisor | None = None,
    ) -> None:
        self._recorder = recorder
        self._sessions = sessions
        self._bounds = bounds or NetworkBounds()
        self._audit = audit
        self._bodies = body_store
        self._recording = recording

    def list(
        self,
        session_id: str,
        *,
        filters: Mapping[str, object] | None = None,
        since_seq: int | None = None,
        until_seq: int | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> dict[str, object]:
        session = self._session(session_id)
        epoch = session.network_seq
        compiled = self._compiled(filters, since_seq=since_seq, until_seq=until_seq)
        page_size = check_page_limit(limit, self._bounds)
        after_seq = self._cursor_seq(cursor, compiled.since_seq)
        page = self._recorder.query(
            session_id,
            compiled,
            limit=page_size,
            after_seq=after_seq,
            network_seq=epoch,
        )
        return {
            "session_id": session.session_id,
            "tab_id": session.tab_id,
            "records": [record.to_dict() for record in page.records],
            "next_cursor": page.next_cursor,
            "truncated": page.truncated,
            "oldest_seq": page.oldest_seq,
            "network_seq": epoch,
        }

    def get(
        self,
        session_id: str,
        request_id: str,
        *,
        include_body: bool = True,
        body_limit: int | None = None,
        body_offset: int = 0,
    ) -> dict[str, object]:
        session = self._session(session_id)
        epoch = session.network_seq
        target = require_request_id(request_id)
        limit = check_body_limit(body_limit, self._bounds)
        offset = check_body_offset(body_offset, self._bounds)
        if not isinstance(include_body, bool):
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "include_body must be a boolean",
                details={"param": "include_body"},
            )
        lookup = self._recorder.get(session_id, target, network_seq=epoch)
        record = require_record(lookup, target)
        body = record.response_body
        request_body = record.request_body
        payload = record.to_dict()
        payload.update(
            {
                "session_id": session.session_id,
                "tab_id": session.tab_id,
                "include_body": include_body,
                "body_limit": limit,
                "body_offset": offset,
                "body_bytes": body.size,
                "body_available": body.available,
                "body_unavailable_reason": body.unavailable_reason,
                "request_body_bytes": request_body.size,
                "request_body_available": request_body.available,
                "request_body_unavailable_reason": request_body.unavailable_reason,
            }
        )
        apply_body(
            payload,
            "body",
            body,
            include_body=include_body,
            limit=limit,
            offset=offset,
            bodies=self._bodies,
        )
        apply_body(
            payload,
            "request_body",
            request_body,
            include_body=include_body,
            limit=limit,
            offset=offset,
            bodies=self._bodies,
        )
        if body.truncated:
            payload["truncated_reason"] = "capture_cap"
        if request_body.truncated:
            payload["request_truncated_reason"] = "capture_cap"
        return payload

    def summary(
        self,
        session_id: str,
        *,
        filters: Mapping[str, object] | None = None,
        since_seq: int | None = None,
        until_seq: int | None = None,
    ) -> dict[str, object]:
        session = self._session(session_id)
        epoch = session.network_seq
        compiled = self._compiled(filters, since_seq=since_seq, until_seq=until_seq)
        summary = self._recorder.summary(session_id, compiled, network_seq=epoch)
        return {
            "session_id": session.session_id,
            "tab_id": session.tab_id,
            "total": summary.total,
            "by_kind": summary.by_kind,
            "by_status": summary.by_status,
            "by_host": summary.by_host,
            "failed": summary.failed,
            "frames": summary.frames,
            "oldest_seq": summary.oldest_seq,
            "network_seq": epoch,
            "truncated": summary.truncated,
        }

    def stats(self, session_id: str) -> dict[str, object]:
        session = self._session(session_id)
        epoch = session.network_seq
        stats = self._recorder.stats(session_id, network_seq=epoch)
        durable = stats.disk_path is not None
        recording = self._recording.status() if self._recording is not None else None
        return {
            "session_id": session.session_id,
            "tab_id": session.tab_id,
            "ring_size": stats.ring_size,
            "capacity": stats.capacity,
            "appended": stats.appended,
            "evicted": stats.evicted,
            "known": stats.known,
            "oldest_seq": stats.oldest_seq,
            "network_seq": epoch,
            "stored_bodies": stats.stored_bodies,
            "disk_bytes": stats.disk_bytes if durable else 0,
            "disk_path": stats.disk_path if durable else None,
            "disk_truncated": stats.disk_truncated,
            "retention_days": self._bounds.retention_days if durable else None,
            "recording": stats.recording,
            "recording_owner": recording.owner_id if recording is not None else None,
            "interrupted_records": (
                list(recording.interrupted_records) if recording is not None else []
            ),
            "interrupted_at_ms": recording.interrupted_at_ms if recording is not None else None,
            "recovery": recovery_facts(recording),
            "spilled": stats.spilled,
            "body_truncated": stats.body_truncated,
            "inline_bytes": stats.inline_bytes,
            "body_bytes_max": min(self._bounds.body_bytes_max, self._bounds.body_bytes_cap),
        }

    def health(self) -> dict[str, object]:
        """Aggregate counters for `page_meta`; one projection owner (T-911)."""
        return network_health(self._sessions, self.stats, self._recording)

    def clear(
        self,
        session_id: str,
        *,
        tab_id: str | None = None,
        disk: bool = False,
    ) -> dict[str, object]:
        session = self._session(session_id)
        epoch = session.network_seq
        target = self._clear_target(session, tab_id, disk)
        result = self._recorder.clear(session_id, tab_id=target)
        if result is None and target != session.tab_id:
            raise PageHandError(
                ErrorCode.SESSION_NOT_FOUND,
                "tab not found in this session",
                details={"tab_id": target},
            )
        cleared = result or 0
        segment = self._recorder.clear_disk(session_id, target) if disk else None
        if disk and self._recording is not None:
            self._recording.recount(session_id)
        audit_network_clear(
            self._audit,
            session_id=session_id,
            tab_id=target,
            count=cleared + (segment.removed if segment is not None else 0),
        )
        return {
            "session_id": session.session_id,
            "tab_id": target,
            "cleared": cleared,
            "disk": disk,
            "disk_removed": segment.removed if segment is not None else 0,
            "disk_bytes": segment.bytes if segment is not None else 0,
            "network_seq": epoch,
        }

    # -- internals ---------------------------------------------------------

    def _clear_target(self, session: Session, tab_id: str | None, disk: bool) -> str:
        """One validator for the two clear flags, before any mutation (A42)."""
        if tab_id is not None and (not isinstance(tab_id, str) or not tab_id):
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "tab_id must be a non-empty string",
                details={"param": "tab_id"},
            )
        if not isinstance(disk, bool):
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "disk must be a boolean",
                details={"param": "disk"},
            )
        if tab_id is not None:
            return tab_id
        return session.tab_id

    def _session(self, session_id: str) -> Session:
        return self._sessions.get(session_id)

    def _compiled(
        self,
        filters: Mapping[str, object] | None,
        *,
        since_seq: int | None,
        until_seq: int | None,
    ) -> CompiledFilter:
        if filters is None:
            raw: dict[str, object] = {}
        elif isinstance(filters, Mapping):
            raw = dict(filters)
        else:
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "filters must be an object",
                details={"param": "filters"},
            )
        if since_seq is not None:
            raw["since_seq"] = since_seq
        if until_seq is not None:
            raw["until_seq"] = until_seq
        return compile_filter(raw, bounds=self._bounds)

    def _cursor_seq(self, cursor: str | None, since_seq: int | None) -> int:
        start = since_seq if since_seq is not None else 0
        if cursor is None:
            return start
        return max(NetworkCursor.decode(cursor).seq, start)
