"""Network paging, lookup and summary — one owner for window math (A39/A42)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.cursor_token import MAX_CURSOR_CHARS, decode_token, encode_token
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network import MAX_SEQ, NetworkRecord
from pagehand.domain.network_filter import CompiledFilter, matches_filters


@dataclass(frozen=True, slots=True)
class NetworkCursor:
    """Opaque position: the last record seq a reader has seen."""

    seq: int

    def encode(self) -> str:
        return encode_token({"s": self.seq})

    @classmethod
    def decode(cls, value: str) -> NetworkCursor:
        data = decode_token(value, max_chars=MAX_CURSOR_CHARS)
        if data is not None:
            seq = data.get("s")
            if not isinstance(seq, bool) and isinstance(seq, int) and 0 <= seq <= MAX_SEQ:
                return cls(seq=seq)
        raise _cursor_invalid(value)


def _cursor_invalid(value: object) -> PageHandError:
    return PageHandError(
        ErrorCode.CURSOR_INVALID,
        "network cursor is invalid",
        details={"cursor": str(value)[:120]},
    )


@dataclass(frozen=True, slots=True)
class RecordPage:
    records: tuple[NetworkRecord, ...]
    next_cursor: str | None
    truncated: bool
    oldest_seq: int
    network_seq: int


@dataclass(frozen=True, slots=True)
class RecordLookup:
    record: NetworkRecord | None
    known: bool
    oldest_seq: int
    evicted: int


@dataclass(frozen=True, slots=True)
class NetworkSummary:
    total: int
    by_kind: dict[str, int]
    by_status: dict[str, int]
    by_host: dict[str, int]
    failed: int
    frames: int
    oldest_seq: int
    network_seq: int
    truncated: bool


@dataclass(frozen=True, slots=True)
class JournalStats:
    ring_size: int
    capacity: int
    appended: int
    evicted: int
    known: int
    oldest_seq: int
    network_seq: int
    stored_bodies: int
    disk_bytes: int
    disk_path: str | None
    recording: str
    # A48/A54/P1: inline-body budget + durable segment honesty. Defaults keep
    # the test doubles that construct this value source-compatible.
    spilled: int = 0
    body_truncated: int = 0
    inline_bytes: int = 0
    disk_truncated: bool = False


@dataclass(frozen=True, slots=True)
class NetworkActivity:
    """Wait input from the same journal: in-flight requests and last change.

    No second buffer and no Playwright heuristic: ``in_flight`` counts records
    whose response never closed, and ``last_change_ms`` is the recorder's own
    last append/update timestamp (``None`` when the adapter has no clock).
    """

    in_flight: int
    last_change_ms: int | None
    ring_size: int


def window_start(compiled: CompiledFilter, after_seq: int) -> int:
    """One owner for the lower bound: cursor and filter floor, the stricter wins."""
    return max(after_seq, compiled.since_seq or 0)


def in_window(seq: int, start: int, until: int | None) -> bool:
    """One owner for the half-open sequence window used by list and summary."""
    return seq > start and (until is None or seq <= until)


def page_records(
    records: Sequence[NetworkRecord],
    compiled: CompiledFilter,
    *,
    after_seq: int,
    limit: int,
    oldest_seq: int,
    lost_seq: int = 0,
    network_seq: int,
) -> RecordPage:
    """Exclusive cursor, strictly ordered, honest gap + honest page cut.

    The effective floor is the stricter of the caller cursor and the compiled
    ``since_seq`` so a caller can never receive records the filter excludes.
    A legal navigation gap is not data loss: ``truncated`` is driven by the
    journal's lost floor (eviction/clear), never by the first record's seq.
    """
    start = window_start(compiled, after_seq)
    selected = [
        record
        for record in records
        if in_window(record.seq, start, compiled.until_seq) and matches_filters(record, compiled)
    ]
    more = len(selected) > limit
    page = tuple(selected[:limit])
    next_cursor = NetworkCursor(page[-1].seq).encode() if more and page else None
    return RecordPage(
        records=page,
        next_cursor=next_cursor,
        truncated=start < lost_seq or more,
        oldest_seq=oldest_seq,
        network_seq=network_seq,
    )


def require_record(lookup: RecordLookup, request_id: str) -> NetworkRecord:
    if lookup.record is not None:
        return lookup.record
    if lookup.known:
        raise PageHandError(
            ErrorCode.NETWORK_RECORD_EXPIRED,
            "network record was evicted or cleared before the read",
            details={
                "request_id": request_id,
                "oldest_seq": lookup.oldest_seq,
                "evicted": lookup.evicted,
            },
            retryable=False,
        )
    raise PageHandError(
        ErrorCode.NETWORK_RECORD_NOT_FOUND,
        "network record not found in this session",
        details={"request_id": request_id},
        retryable=False,
    )


def host_of(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        # Malformed authority (e.g. an unterminated IPv6 literal) has no host.
        return ""


def summarize(
    records: Iterable[NetworkRecord],
    compiled: CompiledFilter,
    *,
    oldest_seq: int,
    lost_seq: int = 0,
    network_seq: int,
) -> NetworkSummary:
    """Counts come from the same journal and the same matcher as `list`."""
    by_kind: dict[str, int] = {}
    by_status: dict[str, int] = {}
    by_host: dict[str, int] = {}
    failed = 0
    frames = 0
    total = 0
    start = window_start(compiled, 0)
    for record in records:
        if not in_window(record.seq, start, compiled.until_seq):
            continue
        if not matches_filters(record, compiled):
            continue
        total += 1
        by_kind[record.kind] = by_kind.get(record.kind, 0) + 1
        host = host_of(record.url)
        by_host[host] = by_host.get(host, 0) + 1
        if record.status is not None:
            status = str(record.status)
            by_status[status] = by_status.get(status, 0) + 1
        if record.failed:
            failed += 1
        frames += record.frames
    return NetworkSummary(
        total=total,
        by_kind=by_kind,
        by_status=by_status,
        by_host=by_host,
        failed=failed,
        frames=frames,
        oldest_seq=oldest_seq,
        network_seq=network_seq,
        truncated=start < lost_seq,
    )


def _limit(param: str, value: object, low: int, high: int) -> PageHandError:
    return PageHandError(
        ErrorCode.LIMIT_EXCEEDED,
        f"{param} out of range",
        details={"param": param, "value": value, "min": low, "max": high},
    )


def check_page_limit(limit: int | None, bounds: NetworkBounds) -> int:
    value = bounds.page_default if limit is None else limit
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 1
        or value > bounds.page_max
    ):
        raise _limit("limit", value, 1, bounds.page_max)
    return value


def check_body_limit(limit: int | None, bounds: NetworkBounds) -> int:
    value = bounds.body_default if limit is None else limit
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 1
        or value > bounds.body_cap
    ):
        raise _limit("body_limit", value, 1, bounds.body_cap)
    return value


def check_body_offset(offset: int, bounds: NetworkBounds) -> int:
    if (
        isinstance(offset, bool)
        or not isinstance(offset, int)
        or offset < 0
        or offset > bounds.body_artifact_max
    ):
        raise _limit("body_offset", offset, 0, bounds.body_artifact_max)
    return offset


__all__ = [
    "JournalStats",
    "NetworkActivity",
    "NetworkCursor",
    "NetworkSummary",
    "RecordLookup",
    "RecordPage",
    "check_body_limit",
    "check_body_offset",
    "check_page_limit",
    "host_of",
    "in_window",
    "page_records",
    "require_record",
    "summarize",
    "window_start",
]
