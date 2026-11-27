"""Download records, policy defaults and the bounded per-session ledger.

Why: a download is a byte-owning resource with a browser-provided name and URL.
The record is the agent-visible fact, the ledger is the one owner of the
per-session sequence, the byte-owning count and the bounded fileless ring
(ARCH-DOWNLOADS §6.2a). Nothing here performs I/O, decides a state transition or
touches an engine object: the FSM lives in ``download_state``, the jail in the
filesystem adapter and the ordering in ``application/downloads`` (K1/A05).

The ledger never evicts a record that owns or owned bytes; only the four fileless
terminal states (``blocked``/``failed``/``canceled``/``discarded``) are reaped by
age, so a hostile page cannot grow memory with failed attempts while a saved row
stays visible (T-1033).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from pagehand.domain.download_state import (
    DownloadState,
    owns_bytes,
)

# Fixed design bounds (ARCH-DOWNLOADS §6.1): a fileless row is a diagnostic, not
# durable history; the record set is therefore at most max_files + 64 rows.
MAX_FILELESS = 64
DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 200
MIME_SOURCE_RECORD = "network_record"
MIME_SOURCE_UNKNOWN = "unknown"

# Bounded reason vocabulary (docs/API-DOWNLOADS.md §1.1); anything else is an
# engine failure, never copied verbatim into a sink.
REASON_CLASSES = frozenset(
    {
        "size_limit",
        "file_limit",
        "quota_limit",
        "engine_error",
        "no_path",
        "network_error",
        "bridge_error",
        "save_error",
        "session_close",
        "retention",
    }
)
# The ring keeps an observability row for a download that never owned bytes.
_RING_STATES = frozenset(
    {
        DownloadState.BLOCKED,
        DownloadState.FAILED,
        DownloadState.CANCELED,
        DownloadState.DISCARDED,
    }
)
# Byte-owning records that are not yet published (ephemeral quota accounting).
_UNSAVED_STATES = frozenset({DownloadState.COMPLETED, DownloadState.SAVING})


def bounded_reason(value: str | None) -> str:
    """The one reason normalizer: a known class or ``engine_error``."""
    if value is None:
        return "engine_error"
    text = value.strip().lower()
    return text if text in REASON_CLASSES else "engine_error"


@dataclass(frozen=True, slots=True)
class DownloadPolicy:
    """Effective operator policy; read by the service, never mutated by a tool.

    Defaults mirror ARCH-DOWNLOADS §6.1. Validation of ranges belongs to the
    composition/config owner (``CONFIG_INVALID`` at startup), not to this
    value object, so the same defaults are usable in fakes.
    """

    enabled: bool = True
    root: str = "runtime/downloads"
    max_bytes: int = 1_073_741_824
    max_files: int = 100
    quota_bytes: int = 4_294_967_296
    retention_ms: int = 604_800_000
    staging_ttl_ms: int = 86_400_000
    fileless_max: int = MAX_FILELESS
    sweep_interval_ms: int = 3_600_000


class DownloadRecord:
    """One browser download; the engine handle lives in the application state.

    A mutable lifecycle entity, not a DTO: the application advances ``state``
    through ``download_state.advance`` and fills measured facts (bytes, sha256,
    published path) as the download completes and is saved. ``__slots__`` keeps
    it a closed shape; there is no public setter for a state transition (the
    only writer is ``DownloadTransitions``), so an illegal jump still has to go
    through the FSM owner (B06).
    """

    __slots__ = (
        "download_id",
        "seq",
        "state",
        "suggested_filename",
        "url",
        "page_url",
        "at_ms",
        "completed_ms",
        "bytes",
        "staging_path",
        "sha256",
        "mime",
        "mime_source",
        "filename",
        "path",
        "reason",
        "overwrite",
    )

    def __init__(
        self,
        download_id: str,
        seq: int,
        state: DownloadState,
        suggested_filename: str = "",
        url: str = "",
        page_url: str = "",
        at_ms: int = 0,
        completed_ms: int | None = None,
        bytes: int | None = None,
        staging_path: str = "",
        sha256: str | None = None,
        mime: str | None = None,
        mime_source: str = MIME_SOURCE_UNKNOWN,
        filename: str | None = None,
        path: str | None = None,
        reason: str | None = None,
        overwrite: bool = False,
    ) -> None:
        self.download_id = download_id
        self.seq = seq
        self.state = state
        self.suggested_filename = suggested_filename
        self.url = url
        self.page_url = page_url
        self.at_ms = at_ms
        self.completed_ms = completed_ms
        self.bytes = bytes
        self.staging_path = staging_path
        self.sha256 = sha256
        self.mime = mime
        self.mime_source = mime_source
        self.filename = filename
        self.path = path
        self.reason = reason
        self.overwrite = overwrite


class DownloadDiagnostics:
    """Bounded per-session counters surfaced by ``download_policy``.

    Mutable counters by design (the bridge increments them); a frozen value
    object would force a replace on every callback for no safety gain.
    """

    __slots__ = (
        "early_dropped",
        "popup_rejected",
        "late_callbacks",
        "sweep_truncated",
        "last_sweep_ms",
    )

    def __init__(
        self,
        early_dropped: int = 0,
        popup_rejected: int = 0,
        late_callbacks: int = 0,
        sweep_truncated: bool = False,
        last_sweep_ms: int = 0,
    ) -> None:
        self.early_dropped = early_dropped
        self.popup_rejected = popup_rejected
        self.late_callbacks = late_callbacks
        self.sweep_truncated = sweep_truncated
        self.last_sweep_ms = last_sweep_ms


class DownloadLedger:
    """Per-session record set: one sequence, one byte-owning count, one ring."""

    def __init__(self, fileless_max: int = MAX_FILELESS) -> None:
        self._records: dict[str, DownloadRecord] = {}
        self._fileless: deque[str] = deque()
        self._fileless_max = max(1, fileless_max)
        self._seq = 0
        self.records_evicted = 0

    @property
    def seq(self) -> int:
        """The last sequence handed out; ``0`` means no record yet."""
        return self._seq

    def create(
        self,
        download_id: str,
        *,
        suggested_filename: str,
        url: str,
        page_url: str,
        at_ms: int,
    ) -> DownloadRecord:
        """Allocate the next per-session sequence and the ``observed`` record."""
        self._seq += 1
        record = DownloadRecord(
            download_id=download_id,
            seq=self._seq,
            state=DownloadState.OBSERVED,
            suggested_filename=suggested_filename,
            url=url,
            page_url=page_url,
            at_ms=at_ms,
        )
        self._records[download_id] = record
        self._ring(record)
        return record

    def get(self, download_id: str) -> DownloadRecord | None:
        return self._records.get(download_id)

    def all(self) -> list[DownloadRecord]:
        """Newest first; the caller filters and pages without re-sorting."""
        return sorted(self._records.values(), key=lambda item: item.seq, reverse=True)

    def byte_owning(self) -> int:
        """Records countable against ``max_files`` (in_progress/completed/saving/saved)."""
        return sum(1 for record in self._records.values() if owns_bytes(record.state))

    def unsaved_bytes(self) -> int:
        """Completed-but-unpublished bytes (ephemeral quota accounting, ARCH §6.2)."""
        return sum(
            record.bytes or 0
            for record in self._records.values()
            if record.state in _UNSAVED_STATES
        )

    def saved_paths(self, *, exclude_id: str) -> set[str]:
        """Published paths of other live records; overwrite may not target them."""
        return {
            record.path
            for record in self._records.values()
            if record.state is DownloadState.SAVED
            and record.path is not None
            and record.download_id != exclude_id
        }

    def settle(self, record: DownloadRecord) -> None:
        """Re-classify after a transition: a fileless terminal row enters the ring."""
        self._ring(record)

    def reset(self) -> None:
        """Drop every record; the caller has already finalized and notified."""
        self._records.clear()
        self._fileless.clear()

    def _ring(self, record: DownloadRecord) -> None:
        if record.state not in _RING_STATES or record.download_id in self._fileless:
            return
        self._fileless.append(record.download_id)
        while len(self._fileless) > self._fileless_max:
            # Ring ids only ever name a live record; a missing one is a broken
            # invariant, so it surfaces instead of being silently counted (A10).
            self._records.pop(self._fileless.popleft())
            self.records_evicted += 1


__all__ = [
    "DEFAULT_LIST_LIMIT",
    "MAX_FILELESS",
    "MAX_LIST_LIMIT",
    "MIME_SOURCE_RECORD",
    "MIME_SOURCE_UNKNOWN",
    "REASON_CLASSES",
    "DownloadDiagnostics",
    "DownloadLedger",
    "DownloadPolicy",
    "DownloadRecord",
    "bounded_reason",
]
