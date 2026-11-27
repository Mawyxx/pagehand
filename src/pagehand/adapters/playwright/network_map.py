"""Playwright network value mapping — pure(ish) helpers for the bridge.

Kept beside the bridge (A11): every function here maps one Playwright object to
one ingest value and owns no state. Bodies obey one policy: a body is truncated
only when the *decoded* payload exceeds ``body_artifact_max``. The wire size
reported by ``Request.sizes()`` is transport metadata, not the decoded payload
size, so it never decides whether a gzip/brotli/chunked body is complete.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, NamedTuple

from playwright.async_api import Error as PlaywrightError

from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.network import RESOURCE_TYPES
from pagehand.domain.network_body import RecordBody
from pagehand.domain.network_ingest_types import IngestRequest


def text(value: object) -> str:
    return "" if value is None else str(value)


def listen(source: Any, event: str, handler: Callable[..., object]) -> None:
    install = getattr(source, "on", None)
    if callable(install):
        install(event, handler)


def drop_listener(source: Any, event: str, handler: Callable[..., object]) -> None:
    remove = getattr(source, "remove_listener", None)
    if not callable(remove):
        return
    try:
        remove(event, handler)
    except PlaywrightError:
        return


def payload_size(payload: object) -> int:
    if isinstance(payload, str):
        return len(payload.encode("utf-8"))
    if isinstance(payload, bytes | bytearray):
        return len(payload)
    return 0


def payload_opcode(payload: object) -> str:
    return "binary" if isinstance(payload, bytes | bytearray) else "text"


def payload_data(payload: object) -> bytes | None:
    """Frame bytes for the one stream store; ``None`` means honestly uncaptured."""
    if isinstance(payload, str):
        return payload.encode("utf-8")
    if isinstance(payload, bytes | bytearray):
        return bytes(payload)
    return None


def mime_type(headers: tuple[tuple[str, str], ...]) -> str:
    for name, value in headers:
        if name.lower() == "content-type":
            return value
    return ""


def resource_type(request: Any) -> str:
    value = text(getattr(request, "resource_type", "other"))
    return value if value in RESOURCE_TYPES else "other"


def navigation_request(request: Any) -> bool:
    probe = getattr(request, "is_navigation_request", None)
    if not callable(probe):
        return False
    try:
        return bool(probe())
    except PlaywrightError:
        return False


def initiator(request: Any, bounds: NetworkBounds) -> dict[str, str]:
    kind = "navigation" if navigation_request(request) else resource_type(request)
    payload = {"type": kind}
    try:
        frame = getattr(request, "frame", None)
    except PlaywrightError:
        frame = None
    if frame is not None:
        payload["frame_url"] = text(getattr(frame, "url", ""))[: bounds.record_url_max]
    return payload


def timing_map(raw: object) -> dict[str, int]:
    if not isinstance(raw, Mapping):
        return {}
    timing: dict[str, int] = {}
    for name, value in raw.items():
        if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
            continue
        timing[str(name)] = int(value)
    return timing


def redirect_chain(request: Any, bounds: NetworkBounds) -> tuple[dict[str, object], ...]:
    chain: list[dict[str, object]] = []
    node = getattr(request, "redirected_from", None)
    while node is not None and len(chain) < bounds.redirect_count_max:
        hop: dict[str, object] = {
            "url": text(getattr(node, "url", "")),
            "method": text(getattr(node, "method", "")),
        }
        previous = getattr(node, "existing_response", None)
        status = getattr(previous, "status", None)
        if isinstance(status, int) and not isinstance(status, bool):
            hop["status"] = status
        chain.append(hop)
        node = getattr(node, "redirected_from", None)
    chain.reverse()
    return tuple(chain)


def request_body(request: Any, bounds: NetworkBounds) -> tuple[RecordBody, int]:
    """Capture the request payload Playwright already holds, capped at storage.

    ``post_data_buffer`` is a property, so this never awaits ``Request.sizes()``
    and the record exists before the request completes. The cap is applied to
    the bytes we actually hold; an oversized payload is not retained.
    """
    try:
        data = getattr(request, "post_data_buffer", None)
    except PlaywrightError:
        return RecordBody(unavailable_reason="capture_failed"), 0
    if not isinstance(data, bytes):
        # No payload was offered (for example a GET); say so honestly.
        return RecordBody(unavailable_reason="not_captured"), 0
    if len(data) > bounds.body_artifact_max:
        return RecordBody(truncated=True, unavailable_reason="capture_cap"), len(data)
    return RecordBody(data=data), len(data)


def ingest_request(
    request: Any,
    *,
    request_id: str,
    tab_id: str,
    navigation_id: str,
    bounds: NetworkBounds,
) -> IngestRequest:
    """One owner for the Playwright-request → ingest DTO mapping (A39).

    The recorder bridge and the route interceptor both create the *same* record
    for the same request, so they must build identical request facts; a second
    copy of this mapping would drift (T-853).
    """
    body, body_size = request_body(request, bounds)
    return IngestRequest(
        request_id=request_id,
        method=text(getattr(request, "method", "GET")) or "GET",
        url=text(getattr(request, "url", "")),
        resource_type=resource_type(request),
        tab_id=tab_id,
        navigation_id=navigation_id,
        headers=header_pairs(request),
        body=body,
        request_bytes=body_size,
        initiator=initiator(request, bounds),
        from_navigation=navigation_request(request),
    )


async def ordered_headers(source: Any) -> tuple[tuple[str, str], ...]:
    """Ordered pairs with duplicates preserved; object form is the fallback."""
    array = getattr(source, "headers_array", None)
    if callable(array):
        try:
            raw = await array()
        except PlaywrightError:
            raw = None
        if isinstance(raw, list | tuple):
            return tuple(
                (text(item.get("name")), text(item.get("value")))
                for item in raw
                if isinstance(item, Mapping)
            )
    return header_pairs(source)


def header_pairs(source: Any) -> tuple[tuple[str, str], ...]:
    """Synchronous object-form headers available at request start.

    Playwright's mapping form is already held by the browser; the ordered
    duplicate-preserving form needs the async ``headers_array()`` read.
    """
    headers = getattr(source, "headers", None)
    if isinstance(headers, Mapping):
        return tuple((text(name), text(value)) for name, value in headers.items())
    return ()


async def reported_size(response: Any) -> int | None:
    """Wire/transfer size reported by the protocol, never the decoded length."""
    request = getattr(response, "request", None)
    sizes = getattr(request, "sizes", None)
    if callable(sizes):
        try:
            payload = await sizes()
        except PlaywrightError:
            payload = None
        value = payload.get("responseBodySize") if isinstance(payload, Mapping) else None
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    headers = getattr(response, "headers", None)
    if isinstance(headers, Mapping):
        raw = headers.get("content-length")
        if isinstance(raw, str) and raw.isdigit():
            return int(raw)
    return None


class CapturedBody(NamedTuple):
    """One capture with both sizes kept apart (A3/A39).

    ``encoded_bytes`` is the wire/transfer size the protocol reported (``None``
    when unknown); ``body_bytes`` is the decoded payload length that was
    observed. They are not interchangeable: gzip/brotli/chunked responses have a
    much smaller encoded size than their decoded body.
    """

    body: RecordBody
    encoded_bytes: int | None
    body_bytes: int


async def response_body(response: Any, bounds: NetworkBounds) -> CapturedBody:
    """Capture the decoded body; truncate only when the decoded bytes exceed the cap."""
    reported = await reported_size(response)
    cap = bounds.body_artifact_max
    if reported is not None and reported > cap:
        # A wire size above the cap still cannot be decoded without buffering
        # past the cap; report the cap instead of a partial body.
        return CapturedBody(
            RecordBody(truncated=True, unavailable_reason="capture_cap"), reported, 0
        )
    fetch = getattr(response, "body", None)
    if not callable(fetch):
        return CapturedBody(RecordBody(unavailable_reason="capture_failed"), reported, 0)
    try:
        data = await fetch()
    except PlaywrightError:
        return CapturedBody(RecordBody(unavailable_reason="capture_failed"), reported, 0)
    if not isinstance(data, bytes):
        return CapturedBody(RecordBody(unavailable_reason="capture_failed"), reported, 0)
    if len(data) > cap:
        # The decoded payload grew past the cap: report it and never slice it.
        return CapturedBody(
            RecordBody(truncated=True, unavailable_reason="capture_cap"),
            reported,
            len(data),
        )
    # Unknown wire size stays unknown; it is not replaced by the decoded length.
    return CapturedBody(RecordBody(data=data), reported, len(data))


__all__ = [
    "CapturedBody",
    "drop_listener",
    "header_pairs",
    "ingest_request",
    "initiator",
    "listen",
    "mime_type",
    "navigation_request",
    "ordered_headers",
    "payload_data",
    "payload_opcode",
    "payload_size",
    "redirect_chain",
    "reported_size",
    "request_body",
    "resource_type",
    "response_body",
    "text",
    "timing_map",
]
