"""Stream sink — the one place a Playwright stream callback becomes a fact.

Split out of the socket bridge (A11): the sink owns the ordinal connection-id
allocator and the drop/failure counters, then delegates to ``NetworkIngest`` and
the one ``StreamStore``. It keeps no frame, no payload and no queue; the caller
forwards first and records only what it forwarded (ADR 0067).
"""

from __future__ import annotations

import time
from collections.abc import Callable

from pagehand.adapters.playwright import network_map as net
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network_ingest_types import IngestFrame, IngestStream
from pagehand.ports.network import NetworkIngestPort, NetworkTarget

_HANDLED_ERRORS = frozenset({"NETWORK_STREAM_CLOSED", "NETWORK_STREAM_NOT_FOUND"})


def _monotonic_ms() -> int:
    return time.monotonic_ns() // 1_000_000


class StreamSink:
    """Write observed frames/tombstones; account for every drop once."""

    def __init__(
        self,
        ingest: NetworkIngestPort,
        session: NetworkTarget,
        *,
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        self._ingest = ingest
        self._session = session
        self._now_ms = now_ms or _monotonic_ms
        self._ordinal = 0
        self._frames_seen = 0
        self.failures = 0
        self.dropped = 0
        self.capped = 0

    def next_id(self) -> str:
        """A bridge ordinal: stable per connection, never ``id(websocket)``."""
        self._ordinal += 1
        return f"{self._session.session_id}:{self._session.tab_id}:ws{self._ordinal}"

    def open(self, connection_id: str, url: str) -> None:
        try:
            self._ingest.stream_open(
                self._session,
                IngestStream(
                    connection_id=connection_id,
                    tab_id=self._session.tab_id,
                    url=url,
                    opened_ms=self._now_ms(),
                ),
            )
        except PageHandError as exc:
            self.note_error(exc)

    def frame(self, connection_id: str, direction: str, payload: object) -> None:
        self._frames_seen += 1
        try:
            self._ingest.stream_frame(
                self._session,
                IngestFrame(
                    connection_id=connection_id,
                    size=net.payload_size(payload),
                    direction=direction,
                    opcode=net.payload_opcode(payload),
                    payload=net.payload_data(payload),
                    at_ms=self._now_ms(),
                    uid=f"{connection_id}:{self._frames_seen}",
                ),
            )
        except PageHandError as exc:
            self.note_error(exc)

    def close(self, connection_id: str, reason: str) -> None:
        """Tombstone once; a repeat is a counted late callback, not an error."""
        try:
            closed = self._ingest.stream_close(self._session, connection_id, reason)
        except PageHandError as exc:
            self.note_error(exc)
            return
        if isinstance(closed, dict) and closed.get("already_closed"):
            self.dropped += 1

    def note_failure(self) -> None:
        self.failures += 1

    def note_drop(self) -> None:
        self.dropped += 1

    def note_error(self, error: PageHandError) -> None:
        if error.code.name in _HANDLED_ERRORS:
            self.dropped += 1
        elif error.code is ErrorCode.LIMIT_EXCEEDED:
            # A frame above the acceptance cap is a bounded drop, not an
            # adapter failure: the size policy did its job (A42/A56).
            self.capped += 1
            self.dropped += 1
        else:
            self.failures += 1


__all__ = ["StreamSink"]
