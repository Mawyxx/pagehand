"""Network body capture and paging — bounded, base64, never masked (ADR 0060)."""

from __future__ import annotations

import base64
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class BodyRef:
    path: str
    bytes: int


@dataclass(frozen=True, slots=True)
class RecordBody:
    data: bytes | None = None
    ref: str | None = None
    captured_bytes: int = 0
    truncated: bool = False
    # A record only claims a body when capture actually produced one.
    available: bool = False
    unavailable_reason: str | None = None

    def __post_init__(self) -> None:
        captured = self.data is not None or self.ref is not None
        if captured and self.unavailable_reason is None:
            object.__setattr__(self, "available", True)
        if not captured:
            object.__setattr__(self, "available", False)
            if self.unavailable_reason is None:
                object.__setattr__(self, "unavailable_reason", "not_captured")

    @property
    def size(self) -> int:
        if self.data is not None:
            return len(self.data)
        return self.captured_bytes


@dataclass(frozen=True, slots=True)
class BodyPage:
    body_b64: str
    body_limit: int
    body_offset: int
    next_body_offset: int | None
    truncated: bool
    body_bytes: int


def capture_policy(total: int, *, capture_max: int, artifact_max: int) -> str:
    """inline | artifact | truncated — never buffer an unbounded body."""
    if total <= capture_max:
        return "inline"
    if total <= artifact_max:
        return "artifact"
    return "truncated"


def page_body(
    body: RecordBody,
    *,
    limit: int,
    offset: int,
    read: Callable[[int, int], bytes] | None = None,
) -> BodyPage:
    """Lossless segmentation; an offset past the end is empty, not an error."""
    total = body.size
    if offset >= total:
        return BodyPage("", limit, offset, None, False, total)
    if body.data is not None:
        chunk = body.data[offset : offset + limit]
    elif read is not None:
        chunk = read(offset, limit)
    else:
        return BodyPage("", limit, offset, None, False, total)
    next_offset = offset + len(chunk)
    more = next_offset < total and not body.truncated
    return BodyPage(
        body_b64=encode_body(chunk),
        body_limit=limit,
        body_offset=offset,
        next_body_offset=next_offset if more else None,
        truncated=more,
        body_bytes=total,
    )


def encode_body(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


__all__ = ["BodyPage", "BodyRef", "RecordBody", "capture_policy", "encode_body", "page_body"]
