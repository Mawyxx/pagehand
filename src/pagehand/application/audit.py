"""Metadata-only audit — never page values or secrets."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class AuditRecord:
    seq: int
    tool: str
    action: str
    session_id: str | None
    element_id: str | None
    snapshot_id: str | None
    duration_ms: int
    result: str
    target_id: str | None = None
    count: int | None = None
    # M4 route audit metadata: the rule id is the target; mode/scope are
    # bounded labels, never payload values (A19/ADR 0060).
    mode: str | None = None
    scope: str | None = None
    # M4 stream audit metadata: a close code and the reason length only; the
    # frame payload and the reason text never reach this sink (A19/ADR 0060).
    code: int | None = None
    reason_chars: int | None = None
    # M5 download audit metadata: an exact byte count, never a name or URL.
    bytes: int | None = None


class AuditLog:
    def __init__(self, capacity: int = 2_000) -> None:
        self._records: list[AuditRecord] = []
        self._capacity = capacity
        self._seq = 0

    @property
    def seq(self) -> int:
        return self._seq

    def record(self, record: AuditRecord) -> AuditRecord:
        self._seq += 1
        stored = AuditRecord(
            seq=self._seq,
            tool=record.tool,
            action=record.action,
            session_id=record.session_id,
            element_id=record.element_id,
            snapshot_id=record.snapshot_id,
            duration_ms=record.duration_ms,
            result=record.result,
            target_id=record.target_id,
            count=record.count,
            mode=record.mode,
            scope=record.scope,
            code=record.code,
            reason_chars=record.reason_chars,
            bytes=record.bytes,
        )
        self._records.append(stored)
        if len(self._records) > self._capacity:
            del self._records[: len(self._records) - self._capacity]
        return stored

    def tail(self, limit: int = 100) -> list[dict[str, Any]]:
        return [asdict(item) for item in self._records[-limit:]]
