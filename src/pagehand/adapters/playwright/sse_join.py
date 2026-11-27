"""The two bounded SSE offer queues — arrival order, fences and early replay.

One half of the join owned by ``SseCorrelator`` (ADR 0068): the recorder side and
the CDP side each keep at most ``MAX_PENDING`` offers; an offer is paired 1:1 only
inside the other side's observation window (F-004), a repeated request id is
counted not re-queued (F-005), and an event that raced ahead of the record offer
waits in a bounded per-candidate queue (F-002) that is replayed on link or
counted as dropped when its candidate disappears. No I/O, no clock, no link
table: ``LINKED`` names the two ids and the correlator owns the pair.
"""

from __future__ import annotations

from collections import deque
from typing import TypeVar

from pagehand.adapters.playwright.sse_offers import (
    AMBIGUOUS,
    EARLY_MAX,
    IGNORED,
    LINK_TTL_MS,
    LINKED,
    MAX_PENDING,
    PENDING,
    RECORD_WINDOW_MS,
    CdpOffer,
    EarlyEvent,
    OfferOutcome,
    RecordOffer,
    in_window,
    normalize_url,
)
from pagehand.domain.network_ingest_types import is_sse_mime

_Offer = TypeVar("_Offer", RecordOffer, CdpOffer)


class SseOfferQueue:
    """Bounded pending offers + the early-event buffer (no store, no clock)."""

    def __init__(
        self,
        *,
        max_pending: int = MAX_PENDING,
        ttl_ms: int = LINK_TTL_MS,
        early_max: int = EARLY_MAX,
    ) -> None:
        self._max_pending = max_pending
        self._ttl_ms = ttl_ms
        self._early_max = early_max
        self._records: deque[RecordOffer] = deque()
        self._candidates: deque[CdpOffer] = deque()
        self._early: dict[str, deque[EarlyEvent]] = {}
        self._early_at: dict[str, int] = {}
        self.records_expired = 0
        self.missing = 0
        self.ambiguous = 0
        self.duplicates = 0
        self.overflow = 0
        self.superseded = 0
        self.stale = 0
        self.early = 0
        self.early_dropped = 0

    # -- offers ------------------------------------------------------------

    def offer_record(self, offer: RecordOffer) -> OfferOutcome:
        """Offer the recorder's response; LINKED names the candidate to pair."""
        url = normalize_url(offer.url)
        if not is_sse_mime(offer.mime):
            return OfferOutcome(IGNORED)
        self.expire(offer.at_ms)
        if self._pending(offer.request_id) is not None:
            self.duplicates += 1  # F-005: one pending offer per record id
            return OfferOutcome(IGNORED)
        stale = self._supersede(url, offer.at_ms)
        matches = [item for item in self._candidates if item.url == url]
        live = [item for item in matches if in_window(item.at_ms, offer.at_ms)]
        self._drop_candidates([item for item in matches if item not in live])
        if len(live) > 1:
            self._drop_candidates(live)  # a guess could steal another's events
            return self._ambiguous(stale, offer.request_id)
        if live:
            candidate = live[0]
            self._candidates.remove(candidate)
            replay = self.take_early(candidate.request_id)
            return OfferOutcome(LINKED, (offer.request_id,), stale, replay, candidate.request_id)
        self._push(self._records, RecordOffer(offer.request_id, url, offer.mime, offer.at_ms))
        return OfferOutcome(PENDING, (offer.request_id,), stale)

    def offer_response(self, offer: CdpOffer) -> OfferOutcome:
        """Offer CDP's response; LINKED names the record the new pair promotes."""
        url = normalize_url(offer.url)
        if not is_sse_mime(offer.mime):
            return OfferOutcome(IGNORED)
        self.expire(offer.at_ms)
        if self._candidate(offer.request_id) is not None:
            self.duplicates += 1  # F-005: a repeated response is the same offer
            return OfferOutcome(IGNORED)
        matches = [item for item in self._records if item.url == url]
        live = [item for item in matches if in_window(item.at_ms, offer.at_ms)]
        stale = self._drop_records([item for item in matches if item not in live])
        if len(live) > 1:
            return self._ambiguous(stale, *(item.request_id for item in live))
        if live:
            record = live[0]
            self._records.remove(record)
            replay = self.take_early(offer.request_id)
            return OfferOutcome(LINKED, (record.request_id,), stale, replay, offer.request_id)
        self._push(self._candidates, CdpOffer(offer.request_id, url, offer.mime, offer.at_ms))
        return OfferOutcome(PENDING, (), stale)

    # -- lookup / lifecycle ------------------------------------------------

    def pending_records(self) -> tuple[str, ...]:
        return tuple(item.request_id for item in self._records)

    def has_candidate(self, request_id: str) -> bool:
        return self._candidate(request_id) is not None

    def take_candidate(self, request_id: str) -> CdpOffer | None:
        """Remove a pending CDP offer (a finished response that never linked)."""
        for item in self._candidates:
            if item.request_id == request_id:
                self._candidates.remove(item)
                self.drop_early(item.request_id)
                return item
        return None

    def expire(self, now_ms: int) -> tuple[RecordOffer, ...]:
        """Drop offers older than the TTL; the caller names the record outcome."""
        cutoff = now_ms - self._ttl_ms
        expired: list[RecordOffer] = []
        while self._records and self._records[0].at_ms < cutoff:
            expired.append(self._records.popleft())
        self.records_expired += len(expired)
        while self._candidates and self._candidates[0].at_ms < cutoff:
            self.drop_early(self._candidates.popleft().request_id)
            self.missing += 1
        for request_id, last_ms in list(self._early_at.items()):
            if last_ms < cutoff:
                self.drop_early(request_id)
        return tuple(expired)

    def reset(self) -> None:
        for request_id in list(self._early):
            self.drop_early(request_id)
        self._records.clear()
        self._candidates.clear()

    # -- early events ------------------------------------------------------

    def can_buffer(self, request_id: str) -> bool:
        """A race is plausible only while a record or this candidate is unlinked."""
        return self.has_candidate(request_id) or bool(self._records)

    def buffer(self, request_id: str, event: EarlyEvent) -> None:
        """Hold one event until its link forms; bounded per id and by id count."""
        queue = self._early.setdefault(request_id, deque())
        queue.append(event)
        self._early_at[request_id] = event.at_ms
        self.early += 1
        while len(queue) > self._early_max:
            queue.popleft()
            self.early_dropped += 1
        while len(self._early) > self._max_pending:
            self.drop_early(next(iter(self._early)))

    def take_early(self, request_id: str) -> tuple[EarlyEvent, ...]:
        self._early_at.pop(request_id, None)
        return tuple(self._early.pop(request_id, ()))

    def drop_early(self, request_id: str) -> None:
        self._early_at.pop(request_id, None)
        self.early_dropped += len(self._early.pop(request_id, ()))

    def stats(self) -> dict[str, int]:
        return {
            "records_expired": self.records_expired,
            "missing": self.missing,
            "ambiguous": self.ambiguous,
            "duplicates": self.duplicates,
            "overflow": self.overflow,
            "superseded": self.superseded,
            "stale": self.stale,
            "early": self.early,
            "early_dropped": self.early_dropped,
            "pending_records": len(self._records),
            "pending_candidates": len(self._candidates),
        }

    # -- internals ---------------------------------------------------------

    def _ambiguous(self, stale: tuple[str, ...], *records: str) -> OfferOutcome:
        self.ambiguous += 1
        return OfferOutcome(AMBIGUOUS, tuple(records), stale)

    def _pending(self, request_id: str) -> RecordOffer | None:
        return next((item for item in self._records if item.request_id == request_id), None)

    def _candidate(self, request_id: str) -> CdpOffer | None:
        return next((item for item in self._candidates if item.request_id == request_id), None)

    def _supersede(self, url: str, at_ms: int) -> tuple[str, ...]:
        """F-004: a newer record drops expired pending records for the same URL."""
        superseded: list[str] = []
        for record in list(self._records):
            if record.url == url and record.at_ms + RECORD_WINDOW_MS < at_ms:
                self._records.remove(record)
                self.superseded += 1
                superseded.append(record.request_id)
        return tuple(superseded)

    def _drop_candidates(self, items: list[CdpOffer]) -> None:
        """A dropped candidate names no connection: count it, never invent one."""
        for item in items:
            self._candidates.remove(item)
            self.drop_early(item.request_id)
        self.stale += len(items)

    def _drop_records(self, items: list[RecordOffer]) -> tuple[str, ...]:
        dropped: list[str] = []
        for item in items:
            self._records.remove(item)
            dropped.append(item.request_id)
        self.stale += len(dropped)
        return tuple(dropped)

    def _push(self, queue: deque[_Offer], offer: _Offer) -> None:
        queue.append(offer)
        while len(queue) > self._max_pending:
            dropped = queue.popleft()
            self.overflow += 1
            if isinstance(dropped, CdpOffer):
                self.drop_early(dropped.request_id)


__all__ = ["SseOfferQueue"]
