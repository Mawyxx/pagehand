"""Network export — HAR 1.2 / NDJSON over the one journal, local-only.

The exporter reads the existing recorder (no second buffer), reuses the filter
compiler for the sequence window, and hands complete records to the streaming
writer. The sink owns ``0600``, atomic replacement and path safety;
``ArtifactService.write`` and the extraction redactor are deliberately not on
this path (ADR 0060). There is no upload surface.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from pagehand.application.network_export_stream import (
    ExportProgress,
    NetworkExportWriter,
    started_at,
)
from pagehand.application.network_har import HAR_SUFFIX, har_prefix
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network import NetworkRecord
from pagehand.domain.network_filter import CompiledFilter, compile_filter
from pagehand.ports.network import BodyStore, NetworkRecorder
from pagehand.ports.network_export import NetworkExportSink
from pagehand.ports.secure_file import FileSecurity

FORMATS = ("har", "ndjson")
DEFAULT_MAX_BYTES = 20_971_520
MAX_BYTES_CAP = 104_857_600


class NetworkExport:
    """One exporter per composed app; reads the recorder, writes a local file."""

    def __init__(
        self,
        recorder: NetworkRecorder,
        sessions: SessionRegistry,
        *,
        sink: NetworkExportSink,
        bounds: NetworkBounds | None = None,
        body_store: BodyStore | None = None,
    ) -> None:
        self._recorder = recorder
        self._sessions = sessions
        self._sink = sink
        self._bounds = bounds or NetworkBounds()
        self._bodies = body_store
        # Names only, never contents: retention needs to delete one session's
        # exports without keeping a second copy of any record (A19/ADR 0060).
        self._by_session: dict[str, list[str]] = {}

    def export(
        self,
        session_id: str,
        *,
        format: str = "har",
        include_bodies: bool = True,
        since_seq: int | None = None,
        until_seq: int | None = None,
        max_bytes: int | None = None,
        path: str | None = None,
    ) -> dict[str, object]:
        session = self._sessions.get(session_id)
        fmt = self._format(format)
        if not isinstance(include_bodies, bool):
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "include_bodies must be a boolean",
                details={"param": "include_bodies"},
            )
        limit = self._max_bytes(max_bytes)
        compiled = compile_filter(
            {"since_seq": since_seq, "until_seq": until_seq}, bounds=self._bounds
        )
        name = self._name(path, session, fmt)
        progress = ExportProgress()
        writer = NetworkExportWriter(
            bodies=self._bodies,
            include_bodies=include_bodies,
            limit=limit,
            progress=progress,
        )
        records = self._records(session, compiled)
        if fmt == "har":
            prefix = har_prefix()
            minimum = len(prefix) + len(HAR_SUFFIX)
            if limit < minimum:
                raise PageHandError(
                    ErrorCode.LIMIT_EXCEEDED,
                    "max_bytes is too small to hold a HAR document",
                    details={"param": "max_bytes", "min": minimum, "max": MAX_BYTES_CAP},
                )
            chunks = writer.har(records, started=started_at(), prefix=prefix)
        else:
            chunks = writer.ndjson(records)
        ref = self._sink.write(name, chunks)
        self._by_session.setdefault(session.session_id, []).append(Path(ref.path).name)
        return {
            "path": ref.path,
            "format": fmt,
            "bytes": ref.bytes,
            "sha256": ref.sha256,
            "records": progress.records,
            "truncated": progress.truncated,
            "include_bodies": include_bodies,
            "since_seq": compiled.since_seq,
            "until_seq": compiled.until_seq,
            "max_bytes": limit,
            "security": security_facts(self._sink.security_facts()),
            "sensitive": True,
            "local_only": True,
        }

    # -- journal reads ------------------------------------------------------

    def exported_names(self, session_id: str) -> tuple[str, ...]:
        """Names written for this session; the retention owner deletes them."""
        return tuple(self._by_session.get(session_id, ()))

    def forget_session(self, session_id: str) -> None:
        self._by_session.pop(session_id, None)

    def _records(self, session: Session, compiled: CompiledFilter) -> Iterator[NetworkRecord]:
        after = compiled.since_seq or 0
        epoch = session.network_seq
        while True:
            page = self._recorder.query(
                session.session_id,
                compiled,
                limit=self._bounds.page_max,
                after_seq=after,
                network_seq=epoch,
            )
            yield from page.records
            if page.next_cursor is None:
                return
            after = page.records[-1].seq

    # -- bounds -------------------------------------------------------------

    def _format(self, value: object) -> str:
        if not isinstance(value, str) or value not in FORMATS:
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "export format must be har or ndjson",
                details={"param": "format", "allowed": list(FORMATS)},
            )
        return value

    def _max_bytes(self, value: int | None) -> int:
        if value is None:
            return DEFAULT_MAX_BYTES
        if isinstance(value, bool) or not isinstance(value, int):
            raise _limit("max_bytes", {"max": MAX_BYTES_CAP})
        if value < 1:
            raise _limit("max_bytes", {"min": 1, "max": MAX_BYTES_CAP})
        if value > MAX_BYTES_CAP:
            raise _limit("max_bytes", {"value": value, "max": MAX_BYTES_CAP, "cap": MAX_BYTES_CAP})
        return value

    def _name(self, path: str | None, session: Session, fmt: str) -> str:
        if path is None:
            return f"network-{session.network_seq}.{fmt}"
        if not isinstance(path, str) or not path:
            raise PageHandError(
                ErrorCode.POLICY_BLOCKED,
                "network export path must be a non-empty filename",
                details={"param": "path"},
            )
        return path


def security_facts(facts: FileSecurity) -> dict[str, object]:
    """The published leaf's read-back protection, per platform mechanism.

    POSIX reports the exact ``0600`` mode; Windows reports the verified DACL
    ACEs. The caller never receives a constant string that claims a mode the
    host cannot produce (A16 honest facts).
    """
    payload: dict[str, object] = {
        "mechanism": facts.mechanism,
        "verified": facts.verified,
    }
    if facts.mode is not None:
        payload["mode"] = f"{facts.mode:04o}"
    else:
        payload["aces"] = list(facts.aces)
    if facts.reason is not None:
        payload["reason"] = facts.reason
    return payload


def _limit(param: str, details: dict[str, object]) -> PageHandError:
    return PageHandError(
        ErrorCode.LIMIT_EXCEEDED,
        f"{param} is outside the export bounds",
        details={"param": param, **details},
    )


__all__ = ["DEFAULT_MAX_BYTES", "FORMATS", "MAX_BYTES_CAP", "NetworkExport", "security_facts"]
