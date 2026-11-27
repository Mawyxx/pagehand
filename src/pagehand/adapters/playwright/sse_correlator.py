"""Bounded 1:1 join between the recorder's SSE response and CDP (ADR 0068).

Two observers describe the same SSE response: the network recorder
(``request_id``, ``final_url``, mime, ``at_ms``) and CDP (``requestId``, url,
mime, ``at_ms``). ``SseOfferQueue`` owns the two bounded pending queues, the
observation-window fence (F-004), duplicate-offer counting (F-005) and the
bounded early-event replay (F-002); this module owns the verified link table and
message routing.

Messages route only by CDP ``requestId`` to their one link; dedupe is per link
and only for an id-bearing event, so a reconnect stores redelivered ids on the
new stream while an id-less repeat (a heartbeat) is a new event (F-013). An
unknown request id is counted, never stored. A link closed by
``loadingFinished``/``loadingFailed`` turns a later event into a counted ``late``,
not a reopen. No I/O, no clock, no payload: the caller owns the store.
"""

from __future__ import annotations

from collections import deque

from pagehand.adapters.playwright.sse_join import SseOfferQueue
from pagehand.adapters.playwright.sse_offers import (
    AMBIGUOUS,
    DUPLICATE,
    EARLY,
    EARLY_MAX,
    IGNORED,
    LINK_TTL_MS,
    LINKED,
    MAX_CLOSED,
    MAX_DEDUPE,
    MAX_PENDING,
    PENDING,
    STORED,
    UNKNOWN,
    CdpOffer,
    EarlyEvent,
    MessageOutcome,
    OfferOutcome,
    RecordOffer,
    SseLink,
    digest,
    normalize_url,
)


class SseCorrelator:
    """The verified link table over the bounded offer queues (no store, no clock)."""

    def __init__(
        self,
        *,
        max_pending: int = MAX_PENDING,
        ttl_ms: int = LINK_TTL_MS,
        early_max: int = EARLY_MAX,
    ) -> None:
        self._queue = SseOfferQueue(max_pending=max_pending, ttl_ms=ttl_ms, early_max=early_max)
        self._by_cdp: dict[str, SseLink] = {}
        self._closed: deque[str] = deque()
        self.unknown = 0
        self.late = 0
        self.message_duplicates = 0

    # -- offers ------------------------------------------------------------

    def offer_record(self, offer: RecordOffer) -> OfferOutcome:
        outcome = self._queue.offer_record(offer)
        if outcome.status == LINKED and outcome.cdp_request_id is not None:
            self._pair(
                offer.request_id,
                outcome.cdp_request_id,
                normalize_url(offer.url),
                offer.at_ms,
            )
        return outcome

    def offer_response(self, offer: CdpOffer) -> OfferOutcome:
        if offer.request_id in self._by_cdp:
            self._queue.duplicates += 1  # a repeated callback for a linked response
            return OfferOutcome(IGNORED)
        outcome = self._queue.offer_response(offer)
        if outcome.status == LINKED and outcome.records:
            self._pair(
                outcome.records[0],
                offer.request_id,
                normalize_url(offer.url),
                offer.at_ms,
            )
        return outcome

    # -- messages ----------------------------------------------------------

    def message(
        self,
        cdp_request_id: str,
        event_name: str | None,
        event_id: str | None,
        data: str,
        *,
        at_ms: int = 0,
    ) -> MessageOutcome:
        link = self._by_cdp.get(cdp_request_id)
        if link is None:
            if self._queue.can_buffer(cdp_request_id):
                self._queue.buffer(cdp_request_id, EarlyEvent(event_name, event_id, data, at_ms))
                return MessageOutcome(EARLY)
            if cdp_request_id in self._closed:
                self.late += 1
            else:
                self.unknown += 1
            return MessageOutcome(UNKNOWN)
        if event_id is not None:
            # F-013: only an id-bearing event has a redelivery identity; an
            # id-less repeat is a legitimate new event, never a duplicate.
            mark = digest(event_name, event_id, data)
            if mark in link.digests:
                self.message_duplicates += 1
                return MessageOutcome(DUPLICATE, link)
            link.digests.append(mark)
            while len(link.digests) > MAX_DEDUPE:
                link.digests.popleft()
            link.last_event_id = event_id
        link.frames += 1
        return MessageOutcome(STORED, link, link.frames)

    # -- lifecycle ---------------------------------------------------------

    def link(self, cdp_request_id: str) -> SseLink | None:
        return self._by_cdp.get(cdp_request_id)

    def links(self) -> tuple[SseLink, ...]:
        return tuple(self._by_cdp.values())

    def pending_records(self) -> tuple[str, ...]:
        return self._queue.pending_records()

    def close_link(self, cdp_request_id: str) -> SseLink | None:
        """Terminal for this link; a later message is counted as late, not new."""
        link = self._by_cdp.pop(cdp_request_id, None)
        if link is None:
            return None
        self._closed.append(cdp_request_id)
        while len(self._closed) > MAX_CLOSED:
            self._closed.popleft()
        return link

    def take_candidate(self, cdp_request_id: str) -> CdpOffer | None:
        return self._queue.take_candidate(cdp_request_id)

    def note_missing(self) -> None:
        """A CDP offer finished without a record: counted, never named (F-008)."""
        self._queue.missing += 1

    def expire(self, now_ms: int) -> tuple[RecordOffer, ...]:
        return self._queue.expire(now_ms)

    def reset(self) -> None:
        self._queue.reset()
        self._by_cdp.clear()
        self._closed.clear()

    def stats(self) -> dict[str, int]:
        payload = self._queue.stats()
        payload.update(
            {
                "duplicates": self._queue.duplicates + self.message_duplicates,
                "unknown": self.unknown,
                "late": self.late,
                "links": len(self._by_cdp),
            }
        )
        return payload

    # -- internals ---------------------------------------------------------

    def _pair(self, record_id: str, cdp_request_id: str, url: str, at_ms: int) -> SseLink:
        link = SseLink(record_id=record_id, cdp_request_id=cdp_request_id, url=url, at_ms=at_ms)
        self._by_cdp[cdp_request_id] = link
        return link


__all__ = [
    "AMBIGUOUS",
    "DUPLICATE",
    "EARLY",
    "IGNORED",
    "LINKED",
    "LINK_TTL_MS",
    "MAX_DEDUPE",
    "MAX_PENDING",
    "PENDING",
    "STORED",
    "UNKNOWN",
    "CdpOffer",
    "MessageOutcome",
    "OfferOutcome",
    "RecordOffer",
    "SseCorrelator",
    "SseLink",
    "normalize_url",
]
