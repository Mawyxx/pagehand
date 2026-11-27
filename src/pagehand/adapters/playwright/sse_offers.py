"""SSE offer vocabulary — bounded join values, the two fences and the digest.

Shared by ``SseCorrelator`` (the join) and ``SseCaptureBridge`` (the store edge),
ADR 0068. No I/O, no clock, no payload owner: plain values plus the pure
predicates that bound a join — URL normalization, the per-link dedupe digest,
the observation window (F-004) and the early-event bound (F-002).
"""

from __future__ import annotations

import hashlib
from collections import deque
from dataclasses import dataclass, field

MAX_PENDING = 64
LINK_TTL_MS = 10_000
MAX_DEDUPE = 256
MAX_CLOSED = 256
# F-004: a CDP offer must fall inside the record's observation window; a record
# older than this can never inherit a later connection's events.
RECORD_WINDOW_MS = 2_000
# The two observers are in one process but CDP MonotonicTime is normalized once
# onto the session clock, so a few ms of skew is normal: the window opens early
# by this tolerance and still rejects a record from a previous connection.
OBSERVE_SKEW_MS = 250
# F-002: an event that races ahead of the record offer waits here, bounded.
EARLY_MAX = 64

LINKED = "linked"
PENDING = "pending"
AMBIGUOUS = "ambiguous"
IGNORED = "ignored"
STORED = "stored"
UNKNOWN = "unknown"
DUPLICATE = "duplicate"
EARLY = "early"


def normalize_url(url: object) -> str:
    """Exact URL equality: the fragment names a document part, not a resource."""
    text = "" if url is None else str(url)
    return text.split("#", 1)[0]


def in_window(start_ms: int, at_ms: int) -> bool:
    """The observation window: not older than the skew, not beyond the width."""
    return start_ms - OBSERVE_SKEW_MS <= at_ms <= start_ms + RECORD_WINDOW_MS


def digest(event_name: str | None, event_id: str, data: str) -> str:
    """A duplicate callback is recognised without keeping the payload again."""
    material = f"{event_name or ''}\x1f{event_id}\x1f{data}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class RecordOffer:
    """The network recorder's view of one observed SSE response."""

    request_id: str
    url: str
    mime: str
    at_ms: int


@dataclass(frozen=True, slots=True)
class CdpOffer:
    """CDP's ``Network.responseReceived`` view of one SSE response."""

    request_id: str
    url: str
    mime: str
    at_ms: int


@dataclass(frozen=True, slots=True)
class EarlyEvent:
    """One callback that arrived before its CDP offer was linked (F-002)."""

    event_name: str | None
    event_id: str | None
    data: str
    at_ms: int


@dataclass(frozen=True, slots=True)
class OfferOutcome:
    """One join attempt: promote/deny, stale records, and the ordered replay."""

    status: str
    records: tuple[str, ...] = ()
    stale: tuple[str, ...] = ()
    replay: tuple[EarlyEvent, ...] = ()
    cdp_request_id: str | None = None


@dataclass(slots=True)
class SseLink:
    """One verified record ↔ CDP request pair; the only route for messages."""

    record_id: str
    cdp_request_id: str
    url: str
    at_ms: int
    frames: int = 0
    last_event_id: str | None = None
    digests: deque[str] = field(default_factory=deque)


@dataclass(frozen=True, slots=True)
class MessageOutcome:
    """One event callback: stored (with its ordinal) or refused with a reason."""

    status: str
    link: SseLink | None = None
    index: int = 0


__all__ = [
    "AMBIGUOUS",
    "DUPLICATE",
    "EARLY",
    "EARLY_MAX",
    "IGNORED",
    "LINKED",
    "LINK_TTL_MS",
    "MAX_CLOSED",
    "MAX_DEDUPE",
    "MAX_PENDING",
    "OBSERVE_SKEW_MS",
    "PENDING",
    "RECORD_WINDOW_MS",
    "STORED",
    "UNKNOWN",
    "CdpOffer",
    "EarlyEvent",
    "MessageOutcome",
    "OfferOutcome",
    "RecordOffer",
    "SseLink",
    "digest",
    "in_window",
    "normalize_url",
]
