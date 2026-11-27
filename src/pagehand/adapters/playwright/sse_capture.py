"""SSE capture edge — CDP events, the bounded join and the one frame store.

``CdpNetworkSource`` forwards raw CDP facts, ``SseCorrelator`` decides which
recorder response they belong to, and every accepted event becomes one
``IngestFrame`` with ``wire="sse"`` written through ``NetworkIngestPort`` — the
same ``StreamStore`` the ws path uses (no second buffer, ADR 0068). Rules owned
here: the recorder's response is offered as soon as the response callback sees
``text/event-stream`` (a live body is never buffered) and an event that raced
ahead of it is replayed in arrival order (F-002); capture is promoted to
``available`` only by a verified 1:1 link, every other state is ``unavailable``
with a named reason and fabricates nothing; a CDP ``close`` event (F-003), a
detach or a session close each name their terminal; an event above the 512 KiB
cap is dropped once as an id-bearing metadata row (no invented truncation).
"""

from __future__ import annotations

from typing import Any

from pagehand.adapters.playwright.cdp_events import CdpNetworkSource, StreamClock
from pagehand.adapters.playwright.sse_correlator import (
    AMBIGUOUS,
    IGNORED,
    LINKED,
    STORED,
    SseCorrelator,
)
from pagehand.adapters.playwright.sse_frames import sse_frame
from pagehand.adapters.playwright.sse_offers import (
    CdpOffer,
    EarlyEvent,
    OfferOutcome,
    RecordOffer,
    normalize_url,
)
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network_ingest_types import is_sse_mime
from pagehand.domain.stream import (
    CAPTURE_AVAILABLE,
    CAPTURE_UNAVAILABLE,
    SSE_CAPTURE_AMBIGUOUS,
    SSE_CAPTURE_DETACHED,
    SSE_CAPTURE_FAILED,
    SSE_CAPTURE_NO_EVENT,
    SSE_CAPTURE_PENDING,
    SSE_CAPTURE_REASON,
)
from pagehand.ports.network import NetworkIngestPort, NetworkTarget

STREAM_END = "stream_end"
NETWORK_ERROR = "network_error"
SESSION_CLOSE = "session_close"
_HANDLED = frozenset(
    {ErrorCode.NETWORK_STREAM_CLOSED.name, ErrorCode.NETWORK_STREAM_NOT_FOUND.name}
)


class SseCaptureBridge:
    """One producer per session: CDP in, the one stream store out."""

    def __init__(
        self,
        ingest: NetworkIngestPort,
        session: NetworkTarget,
        *,
        now_ms: Any = None,
        bounds: NetworkBounds | None = None,
        correlator: SseCorrelator | None = None,
    ) -> None:
        self._ingest = ingest
        self._session = session
        self._clock = StreamClock(now_ms)
        self._cap = (bounds or NetworkBounds()).frame_payload_cap
        self._correlator = correlator or SseCorrelator()
        self._source = CdpNetworkSource(self, clock=self._clock)
        self._reason = SSE_CAPTURE_REASON
        self._failure_detail = ""
        self._closed = False
        self.failures = 0
        self.dropped = 0

    # -- lifecycle ---------------------------------------------------------

    async def attach(self, page: Any) -> None:
        """Start the CDP producer; a failure keeps the reason, never a frame."""
        attached = await self._source.attach(page)
        if attached:
            # The producer exists; only the 1:1 link to a record is missing.
            self._reason = SSE_CAPTURE_PENDING
        else:
            self._reason = SSE_CAPTURE_FAILED if self._source.failed else SSE_CAPTURE_REASON

    def stats(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "available": self._source.available,
            "reason": self._reason,
            "detail": self._failure_detail,
            "failures": self.failures + self._source.failures,
            "dropped": self.dropped,
        }
        payload.update(self._correlator.stats())
        return payload

    async def drain(self) -> None:
        """Await the producer's outstanding teardown (deterministic tests)."""
        await self._source.drain()

    def shutdown(self, reason: str = SESSION_CLOSE) -> None:
        """Page/session close: tombstone every linked stream once, then forget."""
        if self._closed:
            return
        self._closed = True
        self._source.detach()
        self._close_links(reason, detach_reason=None)

    def detach(self) -> None:
        """Unexpected CDP detach: the streams stay readable but uncapturable."""
        if self._closed:
            return
        self._closed = True
        for record_id in self._correlator.pending_records():
            self._capture(record_id, CAPTURE_UNAVAILABLE, SSE_CAPTURE_DETACHED)
        self._source.detach()
        self._close_links(SSE_CAPTURE_DETACHED, detach_reason=SSE_CAPTURE_DETACHED)

    def on_detached(self) -> None:
        """The real ``CDPSession`` close event: no producer, name it (F-003)."""
        self.detach()

    # -- recorder side -----------------------------------------------------

    def observe_response(
        self,
        request_id: str,
        url: str,
        mime: str,
        at_ms: int | None = None,
    ) -> None:
        """Offer the recorder's SSE response to the join (no payload copied)."""
        if not is_sse_mime(mime):
            return
        at = self._clock.now() if at_ms is None else at_ms
        self._expire(at)
        if not self._source.available:
            self._capture(request_id, CAPTURE_UNAVAILABLE, self._reason)
            return
        outcome = self._correlator.offer_record(
            RecordOffer(request_id, normalize_url(url), mime, at)
        )
        self._apply(outcome)

    # -- CDP sink ----------------------------------------------------------

    def on_response(self, request_id: str, url: str, mime: str, at_ms: int) -> None:
        if self._closed or not is_sse_mime(mime):
            return
        self._expire(at_ms)
        outcome = self._correlator.offer_response(
            CdpOffer(request_id, normalize_url(url), mime, at_ms)
        )
        self._apply(outcome)

    def on_message(
        self,
        request_id: str,
        event_name: str | None,
        event_id: str | None,
        data: str,
        at_ms: int,
    ) -> None:
        if self._closed:
            return
        self._expire(at_ms)
        outcome = self._correlator.message(request_id, event_name, event_id, data, at_ms=at_ms)
        if outcome.status != STORED or outcome.link is None:
            return
        self._store(outcome.link.record_id, outcome.index, event_name, event_id, data, at_ms)

    def on_finished(self, request_id: str, at_ms: int) -> None:
        self._close(request_id, STREAM_END, at_ms)

    def on_failed(self, request_id: str, error: str, at_ms: int) -> None:
        self._close(request_id, NETWORK_ERROR, at_ms)

    def on_producer_failure(self, reason: str) -> None:
        """No CDP domain means no events: name it, do not invent one."""
        self._reason = SSE_CAPTURE_FAILED
        self._failure_detail = reason
        self.failures += 1
        for record_id in self._correlator.pending_records():
            self._capture(record_id, CAPTURE_UNAVAILABLE, self._reason)
        for link in self._correlator.links():
            self._capture(link.record_id, CAPTURE_UNAVAILABLE, self._reason)

    def expire(self, now_ms: int | None = None) -> None:
        """Make the link TTL observable for a caller with no new callback."""
        self._expire(self._clock.now() if now_ms is None else now_ms)

    # -- internals ---------------------------------------------------------

    def _apply(self, outcome: OfferOutcome) -> None:
        for record_id in outcome.stale:
            self._capture(record_id, CAPTURE_UNAVAILABLE, SSE_CAPTURE_NO_EVENT)
        if outcome.status == LINKED:
            for record_id in outcome.records:
                self._capture(record_id, CAPTURE_AVAILABLE, None)
            self._replay(outcome.cdp_request_id, outcome.replay)
        elif outcome.status == AMBIGUOUS:
            for record_id in outcome.records:
                self._capture(record_id, CAPTURE_UNAVAILABLE, SSE_CAPTURE_AMBIGUOUS)
        elif outcome.status != IGNORED:
            for record_id in outcome.records:
                self._capture(record_id, CAPTURE_UNAVAILABLE, SSE_CAPTURE_PENDING)

    def _replay(self, cdp_request_id: str | None, events: tuple[EarlyEvent, ...]) -> None:
        """F-002: the events that raced the record offer, in arrival order."""
        for event in events:
            outcome = self._correlator.message(
                cdp_request_id or "",
                event.event_name,
                event.event_id,
                event.data,
                at_ms=event.at_ms,
            )
            if outcome.status == STORED and outcome.link is not None:
                self._store(
                    outcome.link.record_id,
                    outcome.index,
                    event.event_name,
                    event.event_id,
                    event.data,
                    event.at_ms,
                )

    def _store(
        self,
        record_id: str,
        index: int,
        event_name: str | None,
        event_id: str | None,
        data: str,
        at_ms: int,
    ) -> None:
        frame = sse_frame(record_id, index, event_name, event_id, data, at_ms, cap=self._cap)
        try:
            self._ingest.stream_frame(self._session, frame)
        except PageHandError as exc:
            self._note(exc)

    def _close(self, request_id: str, reason: str, at_ms: int) -> None:
        if self._closed:
            return
        self._expire(at_ms)
        link = self._correlator.close_link(request_id)
        if link is None:
            if self._correlator.take_candidate(request_id) is not None:
                self._correlator.note_missing()
            return
        try:
            self._ingest.stream_close(self._session, link.record_id, reason)
        except PageHandError as exc:
            self._note(exc)

    def _close_links(self, reason: str, *, detach_reason: str | None) -> None:
        for link in self._correlator.links():
            if detach_reason is not None:
                self._capture(link.record_id, CAPTURE_UNAVAILABLE, detach_reason)
            try:
                self._ingest.stream_close(self._session, link.record_id, reason)
            except PageHandError as exc:
                self._note(exc)
        self._correlator.reset()

    def _capture(self, record_id: str, capture: str, reason: str | None) -> None:
        try:
            self._ingest.stream_capture(self._session, record_id, capture, reason)
        except PageHandError as exc:
            self._note(exc)

    def _expire(self, at_ms: int) -> None:
        for record in self._correlator.expire(at_ms):
            self._capture(record.request_id, CAPTURE_UNAVAILABLE, SSE_CAPTURE_NO_EVENT)

    def _note(self, error: PageHandError) -> None:
        if error.code.name in _HANDLED:
            self.dropped += 1
        else:
            self.failures += 1


__all__ = [
    "NETWORK_ERROR",
    "SESSION_CLOSE",
    "STREAM_END",
    "SseCaptureBridge",
]
