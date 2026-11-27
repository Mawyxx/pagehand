"""In-memory network recorder — the production journal for the M4 slice.

The recorder owns the bounded ring and its per-session lifecycle, but never the
sequence epoch: callers pass the ``Session.network_seq`` allocation in and read
it back from the same session (ARCH-M4 §5). Capture policy, the inline-body
byte budget and the durable NDJSON segment live in ``network_storage`` so this
owner stays a ring with one job.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from pagehand.adapters.memory.network_storage import RecorderStorage
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network import MAX_SEQ, NetworkRecord
from pagehand.domain.network_filter import CompiledFilter
from pagehand.domain.network_ingest import validate_record
from pagehand.domain.network_page import (
    JournalStats,
    NetworkActivity,
    NetworkSummary,
    RecordLookup,
    RecordPage,
    page_records,
    summarize,
)
from pagehand.domain.network_retention import PurgeReport
from pagehand.ports.clock import Clock
from pagehand.ports.network import BodyStore
from pagehand.ports.recording import RecordingSupervisor
from pagehand.ports.secure_file import SecureFile

# Tombstones are kept for recently evicted ids only; the set is bounded by the
# ring capacity plus this window so a long-lived session cannot leak memory.
_EVICTED_WINDOW = 64


class InMemoryNetworkRecorder:
    """Bounded per-session ring; no private epoch, no whole-body reads."""

    def __init__(
        self,
        *,
        bounds: NetworkBounds | None = None,
        bodies: BodyStore | None = None,
        record_to_disk: bool = False,
        disk_root: Path | None = None,
        clock: Clock | None = None,
        secure: SecureFile | None = None,
        recording: RecordingSupervisor | None = None,
    ) -> None:
        self._bounds = bounds or NetworkBounds()
        self._capacity = max(1, min(self._bounds.ring_size, self._bounds.ring_cap))
        self._clock = clock
        self._recording = recording
        self._storage = RecorderStorage(
            bounds=self._bounds,
            bodies=bodies,
            record_to_disk=record_to_disk,
            disk_root=disk_root,
            secure=secure,
            can_write=(None if recording is None else lambda: recording.status().writable),
        )
        self._records: dict[str, list[NetworkRecord]] = {}
        self._known: dict[str, dict[str, int]] = {}
        self._tabs: dict[str, set[str]] = {}
        self._appended: dict[str, int] = {}
        self._evicted: dict[str, int] = {}
        self._lost: dict[str, int] = {}
        self._changed: dict[str, int] = {}

    # -- recorder contract -------------------------------------------------

    def record(self, session_id: str, record: NetworkRecord, *, seq: int) -> NetworkRecord:
        if isinstance(seq, bool) or not isinstance(seq, int) or not 1 <= seq <= MAX_SEQ:
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "record sequence must be a positive bounded integer",
                details={"param": "seq", "value": seq},
            )
        validate_record(record, self._bounds)
        journal = self._records.setdefault(session_id, [])
        known = self._known.setdefault(session_id, {})
        self._tabs.setdefault(session_id, set()).add(record.tab_id)
        self._touch(session_id)
        captured = self._storage.capture(record)
        if record.request_id in known:
            for index, existing in enumerate(journal):
                if existing.request_id == record.request_id:
                    updated = replace(captured, seq=existing.seq)
                    journal[index] = updated
                    self._storage.adjust(session_id, existing, updated)
                    self._storage.append_disk(session_id, updated)
                    self._flush(session_id, journal)
                    return updated
        stored = replace(captured, seq=seq)
        journal.append(stored)
        known[record.request_id] = seq
        self._appended[session_id] = self._appended.get(session_id, 0) + 1
        if len(journal) > self._capacity:
            removed = journal.pop(0)
            self._evicted[session_id] = self._evicted.get(session_id, 0) + 1
            self._lost[session_id] = max(self._lost.get(session_id, 0), removed.seq)
        self._prune_known(journal, known)
        self._storage.charge(session_id, stored)
        self._storage.append_disk(session_id, stored)
        self._flush(session_id, journal)
        return stored

    def query(
        self,
        session_id: str,
        filters: CompiledFilter,
        *,
        limit: int,
        after_seq: int,
        network_seq: int,
    ) -> RecordPage:
        return page_records(
            list(self._records.setdefault(session_id, [])),
            filters,
            after_seq=after_seq,
            limit=limit,
            oldest_seq=self._oldest(session_id, network_seq),
            lost_seq=self._lost.get(session_id, 0),
            network_seq=network_seq,
        )

    def get(self, session_id: str, request_id: str, *, network_seq: int) -> RecordLookup:
        oldest = self._oldest(session_id, network_seq)
        evicted = self._evicted.get(session_id, 0)
        for record in self._records.setdefault(session_id, []):
            if record.request_id == request_id:
                return RecordLookup(
                    record=record,
                    known=True,
                    oldest_seq=oldest,
                    evicted=evicted,
                )
        known = request_id in self._known.get(session_id, {})
        return RecordLookup(record=None, known=known, oldest_seq=oldest, evicted=evicted)

    def summary(
        self,
        session_id: str,
        filters: CompiledFilter,
        *,
        network_seq: int,
    ) -> NetworkSummary:
        return summarize(
            list(self._records.setdefault(session_id, [])),
            filters,
            oldest_seq=self._oldest(session_id, network_seq),
            lost_seq=self._lost.get(session_id, 0),
            network_seq=network_seq,
        )

    def stats(self, session_id: str, *, network_seq: int) -> JournalStats:
        journal = self._records.setdefault(session_id, [])
        storage = self._storage.stats(session_id)
        stored_bodies = sum(
            1 for record in journal if record.response_body.size or record.request_body.size
        )
        return JournalStats(
            ring_size=len(journal),
            capacity=self._capacity,
            appended=self._appended.get(session_id, 0),
            evicted=self._evicted.get(session_id, 0),
            known=len(self._known.get(session_id, {})),
            oldest_seq=self._oldest(session_id, network_seq),
            network_seq=network_seq,
            stored_bodies=stored_bodies,
            disk_bytes=storage.disk_bytes,
            disk_path=self._storage.disk_path(),
            recording=self._recording.status().label if self._recording is not None else "on",
            spilled=storage.spilled,
            body_truncated=storage.body_truncated,
            inline_bytes=storage.inline_bytes,
            disk_truncated=storage.disk_truncated,
        )

    def clear(self, session_id: str, *, tab_id: str | None = None) -> int | None:
        """Scope clear to one tab; ``None`` means the tab was never observed."""
        if tab_id is not None and tab_id not in self._tabs.setdefault(session_id, set()):
            return None
        journal = self._records.setdefault(session_id, [])
        if tab_id is None:
            removed = list(journal)
            kept: list[NetworkRecord] = []
        else:
            removed = [record for record in journal if record.tab_id == tab_id]
            kept = [record for record in journal if record.tab_id != tab_id]
        self._records[session_id] = kept
        self._storage.recount(session_id, kept)
        self._touch(session_id)
        if removed:
            highest = max(record.seq for record in removed)
            self._lost[session_id] = max(self._lost.get(session_id, 0), highest)
        return len(removed)

    def activity(self, session_id: str) -> NetworkActivity:
        """In-flight count + last change from this ring; no second counter store."""
        journal = self._records.setdefault(session_id, [])
        in_flight = sum(1 for record in journal if record.status is None and not record.failed)
        return NetworkActivity(
            in_flight=in_flight,
            last_change_ms=self._changed.get(session_id),
            ring_size=len(journal),
        )

    # -- disk retention ----------------------------------------------------

    def clear_disk(self, session_id: str, tab_id: str | None = None) -> PurgeReport:
        """Remove only the selected session/tab lines from the durable mirror."""
        return self._storage.clear_disk(session_id, tab_id)

    def purge_disk(
        self,
        *,
        older_than_ms: int,
        now_ms: int,
        max_bytes: int | None = None,
    ) -> PurgeReport:
        return self._storage.purge_disk(
            older_than_ms=older_than_ms, now_ms=now_ms, max_bytes=max_bytes
        )

    def body_refs(self, session_id: str) -> tuple[str, ...]:
        return self._storage.body_refs(self._records.get(session_id, []))

    def release(self, session_id: str) -> None:
        """Drop every journal, tombstone and storage counter for a closed session."""
        self._records.pop(session_id, None)
        self._known.pop(session_id, None)
        self._tabs.pop(session_id, None)
        self._appended.pop(session_id, None)
        self._evicted.pop(session_id, None)
        self._lost.pop(session_id, None)
        self._changed.pop(session_id, None)
        self._storage.release(session_id)

    # -- internals ---------------------------------------------------------

    def _flush(self, session_id: str, journal: list[NetworkRecord]) -> None:
        """Budget enforcement is the only writer that can rewrite an old line."""
        self._storage.enforce(
            session_id,
            journal,
            lambda item: self._storage.append_disk(session_id, item),
        )

    def _touch(self, session_id: str) -> None:
        if self._clock is not None:
            self._changed[session_id] = self._clock.now_ms()

    def _oldest(self, session_id: str, network_seq: int) -> int:
        journal = self._records.get(session_id, [])
        return journal[0].seq if journal else network_seq + 1

    def _prune_known(self, journal: list[NetworkRecord], known: dict[str, int]) -> None:
        """Bound live ids + tombstones; the ring alone cannot hold the tombstone map."""
        limit = self._capacity + _EVICTED_WINDOW
        if len(known) <= limit:
            return
        live = {record.request_id for record in journal}
        victims = [key for key in known if key not in live][: len(known) - limit]
        for key in victims:
            known.pop(key)


__all__ = ["InMemoryNetworkRecorder"]
