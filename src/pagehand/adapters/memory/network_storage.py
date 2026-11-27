"""Recorder storage collaborator — capture policy, inline budget, durable mirror.

The recorder owns the ring and the sequence; this owner keeps the three storage
facts beside it: where a captured body lives (inline/artifact/truncated), how
many inline body bytes one session may keep (A48/A54), and the bounded durable
NDJSON segment (A63). Splitting it keeps the recorder under the file-size law
without moving storage behavior into a second recorder.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from pagehand.adapters.fs.network_disk import FsNetworkDisk
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.network import NetworkRecord
from pagehand.domain.network_body import RecordBody, capture_policy
from pagehand.domain.network_retention import PurgeReport
from pagehand.ports.network import BodyStore
from pagehand.ports.secure_file import SecureFile

_CHUNK = 1 << 20


@dataclass(frozen=True, slots=True)
class StorageStats:
    spilled: int
    body_truncated: int
    inline_bytes: int
    disk_bytes: int
    disk_truncated: bool


def inline_bytes(record: NetworkRecord) -> int:
    return sum(
        len(body.data)
        for body in (record.request_body, record.response_body)
        if body.data is not None
    )


class RecorderStorage:
    """One owner for inline-body bytes, spill policy and the durable segment."""

    def __init__(
        self,
        *,
        bounds: NetworkBounds,
        bodies: BodyStore | None,
        record_to_disk: bool,
        disk_root: Path | None,
        secure: SecureFile | None = None,
        can_write: Callable[[], bool] | None = None,
    ) -> None:
        self._bounds = bounds
        self._bodies = bodies
        self._limit = max(1, min(bounds.body_bytes_max, bounds.body_bytes_cap))
        self._can_write = can_write
        self._disk: FsNetworkDisk | None = None
        if record_to_disk and disk_root is not None:
            self._disk = FsNetworkDisk(
                disk_root,
                max_bytes=max(1, min(bounds.disk_bytes_max, bounds.disk_bytes_cap)),
                secure=secure,
            )
        self._inline: dict[str, int] = {}
        self._spilled: dict[str, int] = {}
        self._truncated: dict[str, int] = {}
        self._disk_bytes: dict[str, int] = {}
        self._disk_truncated: dict[str, bool] = {}

    # -- capture -----------------------------------------------------------

    def capture(self, record: NetworkRecord) -> NetworkRecord:
        return replace(
            record,
            request_body=self._capture_body(record.request_body),
            response_body=self._capture_body(record.response_body),
        )

    def _capture_body(self, body: RecordBody) -> RecordBody:
        """One policy owner for both request and response bodies (A39/A61)."""
        if body.data is None or self._bodies is None:
            return body
        policy = capture_policy(
            body.size,
            capture_max=self._bounds.body_capture_max,
            artifact_max=self._bounds.body_artifact_max,
        )
        if policy == "inline":
            return body
        captured = body.data[: self._bounds.body_artifact_max]
        ref = self._bodies.write_stream(_chunks(captured), total_hint=len(captured))
        return RecordBody(
            ref=ref.path,
            captured_bytes=ref.bytes,
            truncated=policy == "truncated",
        )

    # -- inline budget -----------------------------------------------------

    def charge(self, session_id: str, record: NetworkRecord) -> None:
        self._inline[session_id] = self._inline.get(session_id, 0) + inline_bytes(record)

    def adjust(self, session_id: str, before: NetworkRecord, after: NetworkRecord) -> None:
        delta = inline_bytes(after) - inline_bytes(before)
        self._inline[session_id] = max(0, self._inline.get(session_id, 0) + delta)

    def recount(self, session_id: str, journal: Iterable[NetworkRecord]) -> None:
        self._inline[session_id] = sum(inline_bytes(record) for record in journal)

    def enforce(
        self,
        session_id: str,
        journal: list[NetworkRecord],
        write: Callable[[NetworkRecord], None],
    ) -> None:
        """Spill/evict oldest inline bodies until the session budget holds."""
        total = self._inline.get(session_id, 0)
        if total <= self._limit:
            return
        index = 0
        while total > self._limit and index < len(journal):
            record = journal[index]
            before = inline_bytes(record)
            if before:
                material = replace(
                    record,
                    request_body=self._spill_body(record.request_body),
                    response_body=self._spill_body(record.response_body),
                )
                journal[index] = material
                total -= before
                if self._bodies is not None:
                    self._spilled[session_id] = self._spilled.get(session_id, 0) + 1
                else:
                    self._truncated[session_id] = self._truncated.get(session_id, 0) + 1
                write(material)
            index += 1
        self._inline[session_id] = total

    def _spill_body(self, body: RecordBody) -> RecordBody:
        if body.data is None:
            return body
        if self._bodies is None:
            return RecordBody(
                captured_bytes=body.size,
                truncated=True,
                unavailable_reason="budget_evicted",
            )
        ref = self._bodies.write_stream(_chunks(body.data), total_hint=len(body.data))
        return RecordBody(ref=ref.path, captured_bytes=ref.bytes, truncated=body.truncated)

    # -- durable mirror ----------------------------------------------------

    def append_disk(self, session_id: str, record: NetworkRecord) -> None:
        disk = self._disk
        if disk is None or not self._writable():
            return
        written = disk.append(session_id, record)
        if written is None:
            self._disk_truncated[session_id] = True
            return
        self._disk_bytes[session_id] = self._disk_bytes.get(session_id, 0) + written

    def purge_disk(
        self,
        *,
        older_than_ms: int,
        now_ms: int,
        max_bytes: int | None = None,
    ) -> PurgeReport:
        disk = self._disk
        if disk is None or not self._writable():
            return PurgeReport(removed=0, bytes=0)
        report = disk.purge(older_than_ms=older_than_ms, now_ms=now_ms, max_bytes=max_bytes)
        self._disk_bytes = disk.segment_bytes()
        return report

    def clear_disk(self, session_id: str, tab_id: str | None = None) -> PurgeReport:
        disk = self._disk
        if disk is None or not self._writable():
            return PurgeReport(removed=0, bytes=0)
        report = disk.clear_segment(session_id, tab_id)
        if report.removed:
            self._disk_bytes = disk.segment_bytes()
        return report

    def _writable(self) -> bool:
        """A sweep or clear never touches a segment another live process owns."""
        return self._can_write is None or self._can_write()

    def body_refs(self, journal: Iterable[NetworkRecord]) -> tuple[str, ...]:
        refs: list[str] = []
        for record in journal:
            for body in (record.request_body, record.response_body):
                if body.ref is not None:
                    refs.append(body.ref)
        return tuple(refs)

    # -- lifecycle / read --------------------------------------------------

    def stats(self, session_id: str) -> StorageStats:
        return StorageStats(
            spilled=self._spilled.get(session_id, 0),
            body_truncated=self._truncated.get(session_id, 0),
            inline_bytes=self._inline.get(session_id, 0),
            disk_bytes=self._disk_bytes.get(session_id, 0),
            disk_truncated=self._disk_truncated.get(session_id, False),
        )

    def disk_path(self) -> str | None:
        return str(self._disk.path) if self._disk is not None else None

    def release(self, session_id: str) -> None:
        for store in (
            self._inline,
            self._spilled,
            self._truncated,
            self._disk_bytes,
            self._disk_truncated,
        ):
            store.pop(session_id, None)


def _chunks(data: bytes) -> Iterable[bytes]:
    for start in range(0, len(data), _CHUNK):
        yield data[start : start + _CHUNK]


__all__ = ["RecorderStorage", "StorageStats", "inline_bytes"]
