"""Network ingest — the one owner that turns browser callbacks into journal facts.

One **new** record consumes one `Session.network_seq` tick; later callbacks update
it in place. Bodies enter as ``RecordBody``/bytes and the recorder's capture owner
applies the spill/truncate policy, so ingest keeps no second copy. Stream
lifecycle and frames are delegated to the one ``StreamStore`` (no frame map, no
second buffer), including the ADR 0068 SSE capture promotion.
"""

from __future__ import annotations

from dataclasses import replace

from pagehand.application.events import EventService
from pagehand.application.network_ingest_build import (
    frame_append,
    request_record,
    response_update,
)
from pagehand.application.network_sse import promote_capture, register_sse
from pagehand.application.network_stream_link import StreamLink
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.network import NetworkRecord, advance_epoch
from pagehand.domain.network_ingest import (
    require_interception,
    require_request_id,
    require_stream,
    require_stream_open,
)
from pagehand.domain.network_ingest_types import (
    MAX_ERROR_CHARS,
    IngestFrame,
    IngestRequest,
    IngestResponse,
    IngestStream,
    require_connection_id,
    require_frame,
    require_kind,
)
from pagehand.ports.network import NetworkRecorder, NetworkTarget
from pagehand.ports.streams import StreamStore


class NetworkIngest:
    """One ingest writer for the journal, the event ring and the epoch."""

    def __init__(
        self,
        recorder: NetworkRecorder,
        sessions: SessionRegistry,
        events: EventService,
        streams: StreamStore,
        *,
        bounds: NetworkBounds | None = None,
        links: StreamLink | None = None,
    ) -> None:
        self._recorder = recorder
        self._sessions = sessions
        self._events = events
        # One stream store owns every frame and every tombstone; ingest only
        # validates the callback edge and delegates (A56/A14/A39).
        self._streams = streams
        # The recorder remains the only body-capture/policy owner (no second
        # copy); bounds here govern the frame contract only.
        self._bounds = bounds or NetworkBounds()
        self._links = links or StreamLink(streams, recorder, sessions)  # T-866 one count

    # -- requests / responses ---------------------------------------------

    def request_started(
        self, session: NetworkTarget, request: IngestRequest
    ) -> NetworkRecord | None:
        """Create the one record for a request; a tombstoned duplicate is terminal."""
        live = self._session(session)
        target = require_request_id(request.request_id)
        lookup = self._recorder.get(live.session_id, target, network_seq=live.network_seq)
        if lookup.record is not None:
            return lookup.record
        if lookup.known:
            # The id was evicted or cleared. ``known`` is terminal: a duplicate
            # browser callback must never resurrect a dead record (A14).
            return None
        seq = self._allocate(live)
        stored = self._recorder.record(live.session_id, request_record(live, request), seq=seq)
        self._events.record_request(
            live,
            stored.request_id,
            stored.method,
            stored.url,
            stored.resource_type,
        )
        if stored.resource_type == "websocket":
            self._links.remember_request(live.session_id, stored.url, stored.request_id)
        return stored

    def request_intercepted(
        self,
        session: NetworkTarget,
        request: IngestRequest,
        *,
        mode: str,
        rule_id: str,
    ) -> NetworkRecord | None:
        """Mark the one record for this request with the applied rule (T-853).

        The interceptor and the page ``request`` callback share the same
        ``request_id`` and the same creation path, so whichever arrives first
        produces one record; the second call updates it in place.
        """
        mode, rule_id = require_interception(mode, rule_id)
        live = self._session(session)
        stored = self.request_started(live, request)
        if stored is None:
            return None
        if stored.intercepted == mode and stored.rule_id == rule_id:
            return stored
        return self._recorder.record(
            live.session_id,
            replace(stored, intercepted=mode, rule_id=rule_id),
            seq=stored.seq,
        )

    def request_headers(
        self,
        session: NetworkTarget,
        request_id: str,
        headers: tuple[tuple[str, str], ...] | list[tuple[str, str]],
    ) -> NetworkRecord | None:
        """Enrich an existing record with ordered duplicate headers in place.

        This is not a new fact: it keeps the one record, the one seq and the one
        request event created at request start, and only replaces the header
        list (Playwright's async ``headers_array()`` is the ordered source).
        """
        live = self._session(session)
        target = require_request_id(request_id)
        record = self._recorder.get(live.session_id, target, network_seq=live.network_seq).record
        if record is None:
            return None
        pairs = tuple((name, value) for name, value in headers)
        if record.request_header_list == pairs:
            return record
        return self._recorder.record(
            live.session_id,
            replace(record, request_header_list=pairs),
            seq=record.seq,
        )

    def response_received(
        self,
        session: NetworkTarget,
        request_id: str,
        response: IngestResponse,
    ) -> NetworkRecord | None:
        """Close the existing record in place; a late response never resurrects."""
        live = self._session(session)
        target = require_request_id(request_id)
        record = self._recorder.get(live.session_id, target, network_seq=live.network_seq).record
        if record is None:
            return None
        had_status = record.status is not None
        stored = self._recorder.record(
            live.session_id,
            response_update(record, response),
            seq=record.seq,
        )
        if not had_status:
            self._events.record_response(
                live,
                stored.request_id,
                response.status,
                stored.mime_type,
            )
        register_sse(self._streams, live, stored)
        return stored

    def request_failed(
        self,
        session: NetworkTarget,
        request_id: str,
        error: object,
    ) -> NetworkRecord | None:
        """Mark the existing record failed; a repeated callback is idempotent."""
        live = self._session(session)
        target = require_request_id(request_id)
        record = self._recorder.get(live.session_id, target, network_seq=live.network_seq).record
        if record is None:
            return None
        text = str(error)[:MAX_ERROR_CHARS]
        if record.failed and record.error == text:
            return record
        return self._recorder.record(
            live.session_id,
            replace(record, failed=True, error=text),
            seq=record.seq,
        )

    # -- streams (one owner: the StreamStore) ------------------------------

    def stream_open(self, session: NetworkTarget, stream: IngestStream) -> dict[str, object]:
        """Register a connection; reopening an open id is idempotent."""
        live = self._session(session)
        connection_id = require_connection_id(stream.connection_id)
        kind = require_kind(stream.kind)
        connection = self._streams.open(
            live.session_id,
            connection_id,
            tab_id=stream.tab_id or live.tab_id,
            kind=kind,
            url=stream.url,
            opened_ms=stream.opened_ms,
            capture=stream.capture,
            capture_reason=stream.capture_reason,
        )
        if kind == "ws":
            self._links.remember_connection(live.session_id, connection_id, kind, stream.url)
        payload = connection.to_dict()
        payload["already_closed"] = False
        return payload

    def stream_capture(
        self,
        session: NetworkTarget,
        connection_id: str,
        capture: str,
        reason: str | None = None,
    ) -> dict[str, object]:
        """ADR 0068: the SSE capture edge; the store owns legality, no second state."""
        live = self._session(session)
        return promote_capture(self._streams, live.session_id, connection_id, capture, reason)

    def stream_frame(self, session: NetworkTarget, frame: IngestFrame) -> None:
        """Validate the callback edge, then append to the one ring (in order).

        The acceptance limit is per kind: a WebSocket frame stays at the frame
        limit, while an SSE event may fill its own 512 KiB payload cap (T-958).
        """
        live = self._session(session)
        connection_id = require_connection_id(frame.connection_id)
        connection = require_stream(
            self._streams.lookup(live.session_id, connection_id), connection_id
        )
        require_frame(frame, self._limit_for(connection.kind))
        require_stream_open(connection_id, connection.closed, connection.close_reason)
        self._streams.append(live.session_id, connection_id, **frame_append(frame))
        self._links.sync(live.session_id, connection_id)

    def stream_close(
        self,
        session: NetworkTarget,
        connection_id: str,
        reason: str,
    ) -> dict[str, object]:
        """Terminal close; a second close reports ``already_closed``."""
        live = self._session(session)
        target = require_connection_id(connection_id)
        require_stream(self._streams.lookup(live.session_id, target), target)
        connection, already_closed = self._streams.close(live.session_id, target, reason=reason)
        self._links.sync(live.session_id, target)
        payload = connection.to_dict()
        payload["already_closed"] = already_closed
        return payload

    def release(self, session_id: str) -> None:
        """Session-close hook: drop stream ownership and the per-session event bind."""
        self._streams.release(session_id)
        self._events.release_network(session_id)
        self._links.release(session_id)

    # -- internals ---------------------------------------------------------

    def _session(self, session: NetworkTarget) -> Session:
        """Resolve the live session so a callback for a closed tab cannot ingest."""
        live = self._sessions.get(session.session_id)
        self._events.bind_network_ingest(live.session_id)
        return live

    def _frame_limit(self) -> int:
        """A56: the configured frame limit, never above the design ceiling."""
        return min(self._bounds.frame_payload_max, self._bounds.frame_payload_cap)

    def _limit_for(self, kind: str) -> int:
        """Per-kind acceptance: an SSE event has its own 512 KiB payload cap."""
        return self._bounds.frame_payload_cap if kind == "sse" else self._frame_limit()

    def _allocate(self, session: Session) -> int:
        """The session owns the epoch; ingest never keeps a private counter."""
        session.network_seq = advance_epoch(session.network_seq)
        return session.network_seq


__all__ = [
    "IngestFrame",
    "IngestRequest",
    "IngestResponse",
    "IngestStream",
    "NetworkIngest",
]
