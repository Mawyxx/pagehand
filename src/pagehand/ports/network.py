"""Network recorder and body-store ports — small, additive contracts."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol

from pagehand.domain.network import NetworkRecord
from pagehand.domain.network_body import BodyRef
from pagehand.domain.network_filter import CompiledFilter
from pagehand.domain.network_ingest_types import (
    IngestFrame,
    IngestRequest,
    IngestResponse,
    IngestStream,
)
from pagehand.domain.network_page import (
    JournalStats,
    NetworkActivity,
    NetworkSummary,
    RecordLookup,
    RecordPage,
)
from pagehand.domain.network_retention import PurgeReport


class NetworkTarget(Protocol):
    """The live session facts an adapter needs; ``Session`` satisfies it."""

    session_id: str
    tab_id: str
    navigation_id: str


class NetworkIngestPort(Protocol):
    """Application entry the Playwright adapter writes facts into (inbound)."""

    def request_started(
        self, session: NetworkTarget, request: IngestRequest
    ) -> NetworkRecord | None: ...

    def request_intercepted(
        self,
        session: NetworkTarget,
        request: IngestRequest,
        *,
        mode: str,
        rule_id: str,
    ) -> NetworkRecord | None: ...

    def request_headers(
        self, session: NetworkTarget, request_id: str, headers: tuple[tuple[str, str], ...]
    ) -> NetworkRecord | None: ...

    def response_received(
        self, session: NetworkTarget, request_id: str, response: IngestResponse
    ) -> NetworkRecord | None: ...

    def request_failed(
        self, session: NetworkTarget, request_id: str, error: object
    ) -> NetworkRecord | None: ...

    def stream_open(self, session: NetworkTarget, stream: IngestStream) -> dict[str, object]: ...

    def stream_capture(
        self,
        session: NetworkTarget,
        connection_id: str,
        capture: str,
        reason: str | None = None,
    ) -> dict[str, object]: ...

    def stream_frame(self, session: NetworkTarget, frame: IngestFrame) -> None: ...

    def stream_close(
        self, session: NetworkTarget, connection_id: str, reason: str
    ) -> dict[str, object]: ...

    def release(self, session_id: str) -> None: ...


class NetworkRecorder(Protocol):
    """One journal owner per session; the session owns the epoch and passes it in."""

    def record(self, session_id: str, record: NetworkRecord, *, seq: int) -> NetworkRecord: ...

    def query(
        self,
        session_id: str,
        filters: CompiledFilter,
        *,
        limit: int,
        after_seq: int,
        network_seq: int,
    ) -> RecordPage: ...

    def get(self, session_id: str, request_id: str, *, network_seq: int) -> RecordLookup: ...

    def summary(
        self,
        session_id: str,
        filters: CompiledFilter,
        *,
        network_seq: int,
    ) -> NetworkSummary: ...

    def stats(self, session_id: str, *, network_seq: int) -> JournalStats: ...

    def activity(self, session_id: str) -> NetworkActivity: ...

    def clear(self, session_id: str, *, tab_id: str | None = None) -> int | None: ...

    def clear_disk(self, session_id: str, tab_id: str | None = None) -> PurgeReport: ...

    def purge_disk(
        self,
        *,
        older_than_ms: int,
        now_ms: int,
        max_bytes: int | None = None,
    ) -> PurgeReport: ...

    def body_refs(self, session_id: str) -> tuple[str, ...]: ...

    def release(self, session_id: str) -> None: ...


class BodyStore(Protocol):
    """Jailed local body artifact store for captures above the ring cap."""

    def write(self, body: bytes) -> BodyRef: ...

    def write_stream(
        self, chunks: Iterable[bytes], *, total_hint: int | None = None
    ) -> BodyRef: ...

    def read(self, ref: str) -> bytes: ...

    def read_range(self, ref: str, offset: int, limit: int) -> bytes: ...

    def purge(
        self,
        *,
        older_than_ms: int,
        now_ms: int,
        max_bytes: int | None = None,
    ) -> PurgeReport: ...

    def delete(self, ref: str) -> bool: ...


__all__ = ["BodyStore", "NetworkIngestPort", "NetworkRecorder", "NetworkTarget"]
