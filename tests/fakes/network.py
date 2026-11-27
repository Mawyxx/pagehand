"""Test recorder hooks around the production in-memory recorder.

The production adapter owns the ring and calls the same domain owners as the
real composition; the fake adds only test instrumentation (query counter and
an on-query hook) so a test cannot hide a filter/paging drift in a second
implementation.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from pagehand.adapters.memory.network import InMemoryNetworkRecorder as _Recorder
from pagehand.application.session import Session
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.network import MAX_SEQ, NetworkRecord, advance_epoch
from pagehand.domain.network_body import RecordBody
from pagehand.domain.network_filter import CompiledFilter
from pagehand.domain.network_page import RecordPage
from pagehand.ports.clock import Clock
from pagehand.ports.network import BodyStore


def make_record(
    request_id: str,
    *,
    seq: int = 0,
    kind: str = "http",
    tab_id: str = "",
    navigation_id: str = "nav_1",
    method: str = "GET",
    url: str = "https://app.test/",
    final_url: str | None = None,
    status: int | None = 200,
    resource_type: str = "document",
    mime_type: str = "text/html",
    request_headers: Mapping[str, str] | None = None,
    response_headers: Mapping[str, str] | None = None,
    request_header_list: Sequence[tuple[str, str]] | None = None,
    response_header_list: Sequence[tuple[str, str]] | None = None,
    request_body: bytes | None = None,
    response_body: bytes | None = None,
    request_bytes: int | None = None,
    response_bytes: int | None = None,
    timing: Mapping[str, int | None] | None = None,
    initiator: Mapping[str, str] | None = None,
    redirect_chain: Sequence[Mapping[str, object]] = (),
    from_navigation: bool = False,
    failed: bool = False,
    error: str | None = None,
    intercepted: str | None = None,
    rule_id: str | None = None,
    frames: int = 0,
) -> NetworkRecord:
    request_pairs = (
        tuple(request_header_list)
        if request_header_list is not None
        else tuple((request_headers or {}).items())
    )
    response_pairs = (
        tuple(response_header_list)
        if response_header_list is not None
        else tuple((response_headers or {}).items())
    )
    return NetworkRecord(
        request_id=request_id,
        seq=seq,
        kind=kind,
        tab_id=tab_id,
        navigation_id=navigation_id,
        method=method,
        url=url,
        final_url=final_url if final_url is not None else url,
        status=status,
        resource_type=resource_type,
        mime_type=mime_type,
        request_header_list=request_pairs,
        response_header_list=response_pairs,
        request_bytes=len(request_body or b"") if request_bytes is None else request_bytes,
        response_bytes=len(response_body or b"") if response_bytes is None else response_bytes,
        timing=dict(timing or {}),
        initiator=dict(initiator or {}),
        redirect_chain=tuple(dict(item) for item in redirect_chain),
        from_navigation=from_navigation,
        failed=failed,
        error=error,
        intercepted=intercepted,
        rule_id=rule_id,
        frames=frames,
        request_body=RecordBody(data=request_body) if request_body is not None else RecordBody(),
        response_body=(
            RecordBody(data=response_body) if response_body is not None else RecordBody()
        ),
    )


class InMemoryNetworkRecorder(_Recorder):
    """Production ring plus the two hooks the frozen tests need."""

    def __init__(
        self,
        *,
        bounds: NetworkBounds | None = None,
        bodies: BodyStore | None = None,
        record_to_disk: bool = False,
        disk_root: Path | None = None,
        clock: Clock | None = None,
    ) -> None:
        super().__init__(
            bounds=bounds,
            bodies=bodies,
            record_to_disk=record_to_disk,
            disk_root=disk_root,
            clock=clock,
        )
        self.query_calls = 0
        self.on_query: Callable[[], None] | None = None

    def query(
        self,
        session_id: str,
        filters: CompiledFilter,
        *,
        limit: int,
        after_seq: int,
        network_seq: int,
    ) -> RecordPage:
        self.query_calls += 1
        hook = self.on_query
        if hook is not None:
            hook()
        return super().query(
            session_id,
            filters,
            limit=limit,
            after_seq=after_seq,
            network_seq=network_seq,
        )


def allocate(session: Session) -> int:
    """Allocate one epoch tick from the session; tests never invent a seq."""
    session.network_seq = advance_epoch(session.network_seq)
    value = session.network_seq
    assert not isinstance(value, bool) and value <= MAX_SEQ
    return value


__all__ = [
    "InMemoryNetworkRecorder",
    "allocate",
    "make_record",
]
