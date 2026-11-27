"""Event service — one owner for the per-tab ring, push and pull.

Why: navigation, snapshot and action paths all record through this service, so
push delivery and `page_read(mode=events)` can never diverge (A39/T-206).
"""

from __future__ import annotations

from pagehand.application.event_components import NetworkBindings
from pagehand.application.event_network import EventNetworkMixin
from pagehand.application.session import Session
from pagehand.domain.bounds import Bounds
from pagehand.domain.diff import diff_models
from pagehand.domain.download_state import EVENT_STATES, DownloadState
from pagehand.domain.events import (
    MAX_CAPACITY,
    EventCursor,
    EventKind,
    EventRing,
    PageEvent,
)
from pagehand.domain.model import Navigation, PageModel
from pagehand.domain.redact import redact_url
from pagehand.ports.clock import Clock
from pagehand.ports.events import EventSink, EventSource


def record_model_delta(
    events: EventService | None, session: Session, before: PageModel, after: PageModel
) -> None:
    """Record only metadata deltas; the event owner owns coalescing."""
    if events is None:
        return
    if after.page_revision != before.page_revision:
        diff = diff_models(before, after)
        events.record_dom(
            session,
            revision=after.page_revision,
            added=len(diff.added),
            removed=len(diff.removed),
            changed=len(diff.changed),
        )
    if after.console != before.console:
        delta = (after.console.errors - before.console.errors) + (
            after.console.warnings - before.console.warnings
        )
        events.record_console(
            session,
            errors=after.console.errors,
            warnings=after.console.warnings,
            delta=delta,
        )
    if after.page_errors != before.page_errors:
        events.record_page_error(
            session,
            count=len(after.page_errors),
            delta=len(after.page_errors) - len(before.page_errors),
        )


class EventService(EventSource, EventNetworkMixin):
    """Process-only ring per session; one sequence for push and pull."""

    def __init__(
        self,
        clock: Clock,
        bounds: Bounds | None = None,
        *,
        sinks: tuple[EventSink, ...] = (),
    ) -> None:
        self._clock = clock
        self._bounds = bounds or Bounds()
        self._rings: dict[str, EventRing] = {}
        self._sinks: dict[str, dict[str, EventSink]] = {}
        self._watch_sessions: dict[str, str] = {}
        self._seeded_sinks = sinks
        self._watch_seq = 0
        self._network = NetworkBindings()

    # -- push contract -----------------------------------------------------

    def subscribe(self, session: Session, sink: EventSink) -> str:
        self._watch_seq += 1
        watch_id = f"w_{self._watch_seq}"
        self._sinks.setdefault(session.session_id, {})[watch_id] = sink
        self._watch_sessions[watch_id] = session.session_id
        return watch_id

    def unsubscribe(self, watch_id: str) -> bool:
        session_id = self._watch_sessions.pop(watch_id, None)
        if session_id is None:
            return False
        sinks = self._sinks.get(session_id)
        if sinks is None:
            return False
        return sinks.pop(watch_id, None) is not None

    # -- pull contract -----------------------------------------------------

    def pull(
        self,
        session_id: str,
        cursor: int | None,
        limit: int,
    ) -> tuple[PageEvent, ...]:
        self._bounds.check_range("limit", limit, low=1, high=self._bounds.event_pull_max)
        ring = self._ring_for(session_id)
        pending = ring.flush()
        if pending is not None:
            self._deliver(session_id, pending)
        return ring.pull(cursor, limit, self._clock.now_ms(), flush=False)

    def poll(self, session: Session, cursor: str | None, limit: int) -> dict[str, object]:
        self._bounds.check_range("limit", limit, low=1, high=self._bounds.event_pull_max)
        seq = EventCursor.decode(cursor).seq if cursor else None
        events = self.pull(session.session_id, seq, limit)
        ring = self._ring_for(session.session_id)
        next_cursor = events[-1].seq if events else (seq if seq is not None else None)
        return {
            "session_id": session.session_id,
            "tab_id": session.tab_id,
            "events": [event.to_dict() for event in events],
            "next_cursor": EventCursor(next_cursor).encode() if next_cursor is not None else None,
            "oldest_seq": ring.oldest_seq,
            "latest_seq": ring.latest_seq,
            "settle_ms": ring.settle_ms,
            "components": self.components(session.session_id),
        }

    # -- recorders ---------------------------------------------------------

    def record_navigation(self, session: Session, navigation: Navigation) -> PageEvent | None:
        return self._emit(
            session,
            EventKind.NAVIGATION,
            {
                "session_id": session.session_id,
                "tab_id": session.tab_id,
                "navigation_id": navigation.navigation_id,
                "from": redact_url(navigation.from_url),
                "to": redact_url(navigation.to_url),
                "status": navigation.status,
                "ready_state": navigation.ready_state,
                "duration_ms": navigation.duration_ms,
            },
        )

    def record_dom(
        self,
        session: Session,
        *,
        revision: str,
        added: int,
        removed: int,
        changed: int,
    ) -> PageEvent | None:
        return self._emit(
            session,
            EventKind.DOM_MUTATION,
            {
                "session_id": session.session_id,
                "tab_id": session.tab_id,
                "revision": revision,
                "added": added,
                "removed": removed,
                "changed": changed,
                "count": 1,
            },
        )

    def record_console(self, session: Session, *, errors: int, warnings: int, delta: int) -> None:
        self._emit(
            session,
            EventKind.CONSOLE,
            {
                "session_id": session.session_id,
                "tab_id": session.tab_id,
                "errors": errors,
                "warnings": warnings,
                "delta": delta,
            },
        )

    def record_page_error(self, session: Session, *, count: int, delta: int) -> None:
        self._emit(
            session,
            EventKind.PAGE_ERROR,
            {
                "session_id": session.session_id,
                "tab_id": session.tab_id,
                "count": count,
                "delta": delta,
            },
        )

    def record_action(
        self,
        session: Session,
        *,
        index: int,
        action_type: str,
        status: str,
    ) -> None:
        self._emit(
            session,
            EventKind.ACTION,
            {
                "session_id": session.session_id,
                "tab_id": session.tab_id,
                "index": index,
                "type": action_type,
                "status": status,
            },
        )

    def record_download(
        self,
        session: Session,
        *,
        download_id: str,
        state: str,
        bytes: int | None,
        suggested_filename: str,
    ) -> PageEvent | None:
        """One event per terminal download state; metadata only (T-1016/ADR 0060).

        ``suggested_filename`` is agent-visible data (it is the browser's name, not
        page content); the URL, the bytes on disk and the published path never
        enter the event payload. A non-terminal or unknown state emits nothing, so
        a caller cannot mirror an internal transition into the ring.
        """
        try:
            kind_state = DownloadState(state)
        except ValueError:
            return None
        if kind_state not in EVENT_STATES:
            return None
        return self._emit(
            session,
            EventKind.DOWNLOAD,
            {
                "download_id": download_id,
                "state": kind_state.value,
                "bytes": bytes,
                "suggested_filename": suggested_filename,
            },
        )

    # -- truth -------------------------------------------------------------

    def components(self, session_id: str | None = None) -> dict[str, str]:
        payload = {
            "navigation": "available",
            "dom_mutation": "available",
            "console": "available",
            "page_error": "available",
            "action": "available",
        }
        payload.update(self.network_components(session_id))
        return payload

    # -- internals ---------------------------------------------------------

    def _ring_for(self, session_id: str) -> EventRing:
        ring = self._rings.get(session_id)
        if ring is None:
            capacity = max(1, min(self._bounds.event_ring, MAX_CAPACITY))
            ring = EventRing(capacity=capacity, settle_ms=self._bounds.event_settle_ms)
            self._rings[session_id] = ring
            for sink in self._seeded_sinks:
                self.subscribe_sink(session_id, sink)
        return ring

    def subscribe_sink(self, session_id: str, sink: EventSink) -> None:
        self._watch_seq += 1
        watch_id = f"w_{self._watch_seq}"
        self._sinks.setdefault(session_id, {})[watch_id] = sink
        self._watch_sessions[watch_id] = session_id

    def _emit(
        self, session: Session, kind: EventKind, payload: dict[str, object]
    ) -> PageEvent | None:
        ring = self._ring_for(session.session_id)
        pending = ring.flush()
        if pending is not None:
            self._deliver(session.session_id, pending)
        event = ring.append(kind, payload, self._clock.now_ms())
        if event is None:
            return None
        self._deliver(session.session_id, event)
        return event

    def _deliver(self, session_id: str, event: PageEvent) -> None:
        for sink in self._sinks.get(session_id, {}).values():
            sink.push(event)
