"""Ingest record projection — one owner for DTO → record and frame mapping.

``NetworkIngest`` decides *when* a fact exists; this module decides *what* the
record/frame looks like. Splitting keeps the ingest writer inside A11's file limit
and gives request creation, response closure and the frame append contract one
place to evolve.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TypedDict

from pagehand.application.session import Session
from pagehand.domain.network import NetworkRecord
from pagehand.domain.network_ingest_types import (
    IngestFrame,
    IngestRequest,
    IngestResponse,
    as_body,
    kind_of,
)


class FrameAppend(TypedDict):
    """The exact keyword contract of ``StreamStore.append`` for one callback."""

    direction: str
    opcode: str
    size: int
    at_ms: int
    payload: bytes | None
    event: str | None
    event_id: str | None
    uid: str | None
    wire: str
    payload_cap_exceeded: bool


def frame_append(frame: IngestFrame) -> FrameAppend:
    """Map the frozen callback DTO onto the one store's append keywords."""
    return {
        "direction": frame.direction,
        "opcode": frame.opcode,
        "size": frame.size,
        "at_ms": frame.at_ms,
        "payload": frame.payload,
        "event": frame.event,
        "event_id": frame.event_id,
        "uid": frame.uid,
        "wire": frame.wire,
        "payload_cap_exceeded": frame.payload_cap_exceeded,
    }


def request_record(session: Session, request: IngestRequest) -> NetworkRecord:
    body = as_body(request.body)
    return NetworkRecord(
        request_id=request.request_id,
        tab_id=request.tab_id or session.tab_id,
        navigation_id=request.navigation_id or session.navigation_id,
        kind=kind_of(request.resource_type),
        method=request.method,
        url=request.url,
        final_url=request.url,
        resource_type=request.resource_type,
        request_header_list=tuple((name, value) for name, value in request.headers),
        request_bytes=body.size if request.request_bytes is None else request.request_bytes,
        initiator=dict(request.initiator),
        from_navigation=request.from_navigation,
        request_body=body,
    )


def response_update(record: NetworkRecord, response: IngestResponse) -> NetworkRecord:
    body = as_body(response.body)
    return replace(
        record,
        status=response.status,
        mime_type=response.mime_type,
        final_url=response.final_url or record.url,
        response_header_list=tuple((name, value) for name, value in response.headers),
        response_bytes=(0 if response.response_bytes is None else response.response_bytes),
        response_body_bytes=(body.size if response.body_bytes is None else response.body_bytes),
        timing=dict(response.timing),
        redirect_chain=tuple(dict(hop) for hop in response.redirect_chain),
        failed=False,
        error=None,
        response_body=body,
    )


__all__ = ["FrameAppend", "frame_append", "request_record", "response_update"]
