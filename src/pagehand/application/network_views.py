"""Body projection for `page_net.get` — one owner for segmenting and b64 rendering.

Kept out of ``application/network.py`` so the service stays a thin read/clear
owner (A11); the artifact read path keeps the same named error when no body
store is configured.
"""

from __future__ import annotations

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network_body import BodyPage, RecordBody, page_body
from pagehand.ports.network import BodyStore


def apply_body(
    payload: dict[str, object],
    prefix: str,
    body: RecordBody,
    *,
    include_body: bool,
    limit: int,
    offset: int,
    bodies: BodyStore | None,
) -> None:
    request = prefix == "request_body"
    b64_key = "request_body_b64" if request else "body_b64"
    next_key = "request_next_body_offset" if request else "next_body_offset"
    truncated_key = "request_body_truncated" if request else "truncated"
    if include_body and body.available:
        page = body_page(body, limit=limit, offset=offset, bodies=bodies)
        payload[b64_key] = page.body_b64
        payload[next_key] = page.next_body_offset
        payload[truncated_key] = page.truncated
    else:
        payload[b64_key] = None
        payload[next_key] = None
        payload[truncated_key] = False
    if not request:
        payload["body_captured_bytes"] = body.size


def body_page(
    body: RecordBody,
    *,
    limit: int,
    offset: int,
    bodies: BodyStore | None,
) -> BodyPage:
    ref = body.ref
    if ref is None:
        return page_body(body, limit=limit, offset=offset)

    def read(start: int, count: int) -> bytes:
        return read_range(bodies, ref, start, count)

    return page_body(body, limit=limit, offset=offset, read=read)


def read_range(bodies: BodyStore | None, ref: str, start: int, count: int) -> bytes:
    if bodies is None:
        raise PageHandError(
            ErrorCode.ARTIFACT_READ_FAILED,
            "body store is not configured for artifact refs",
            details={"ref": ref},
        )
    return bodies.read_range(ref, start, count)


__all__ = ["apply_body"]
