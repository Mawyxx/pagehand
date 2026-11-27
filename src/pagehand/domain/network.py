"""Network journal value objects — the record DTO and the sequence epoch.

One owner for the agent-visible record shape (STABILITY §11) and for the
session network epoch (ARCH-M4 §5). Filtering/paging live in sibling modules of
the same capability; bodies in ``network_body``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from urllib.parse import urlsplit, urlunsplit

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network_body import RecordBody

KINDS = ("http", "ws", "sse")
MIN_STATUS = 100
MAX_STATUS = 599
MAX_TIMING_KEY_CHARS = 64
RESOURCE_TYPES = (
    "document",
    "xhr",
    "fetch",
    "script",
    "stylesheet",
    "image",
    "font",
    "media",
    "websocket",
    "other",
)
MAX_ID_CHARS = 512
MAX_NAV_CHARS = 256
MAX_METHOD_CHARS = 16
# One owner for the sequence ceiling; filters and paging import it.
MAX_SEQ = 2**53


def _freeze(value: object) -> object:
    """Deep-freeze plain JSON containers so a stored record cannot drift (A14)."""
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, list | tuple):
        return tuple(_freeze(item) for item in value)
    return value


@dataclass(frozen=True, slots=True)
class NetworkRecord:
    """Complete record metadata. Bodies are paged through `get`, never listed."""

    request_id: str
    seq: int = 0
    kind: str = "http"
    tab_id: str = ""
    navigation_id: str = ""
    method: str = ""
    url: str = ""
    final_url: str = ""
    status: int | None = None
    resource_type: str = "other"
    mime_type: str = ""
    request_header_list: tuple[tuple[str, str], ...] = ()
    response_header_list: tuple[tuple[str, str], ...] = ()
    request_bytes: int = 0
    response_bytes: int = 0
    response_body_bytes: int = 0
    timing: Mapping[str, int | None] = field(default_factory=dict)
    initiator: Mapping[str, str] = field(default_factory=dict)
    redirect_chain: tuple[Mapping[str, object], ...] = ()
    from_navigation: bool = False
    failed: bool = False
    error: str | None = None
    intercepted: str | None = None
    rule_id: str | None = None
    frames: int = 0
    request_body: RecordBody = field(default_factory=RecordBody)
    response_body: RecordBody = field(default_factory=RecordBody)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "request_header_list", tuple(tuple(pair) for pair in self.request_header_list)
        )
        object.__setattr__(
            self, "response_header_list", tuple(tuple(pair) for pair in self.response_header_list)
        )
        object.__setattr__(self, "timing", _freeze(self.timing))
        object.__setattr__(self, "initiator", _freeze(self.initiator))
        object.__setattr__(
            self, "redirect_chain", tuple(_freeze(item) for item in self.redirect_chain)
        )

    @property
    def request_headers(self) -> dict[str, str]:
        return header_object(self.request_header_list)

    @property
    def response_headers(self) -> dict[str, str]:
        return header_object(self.response_header_list)

    def to_dict(self) -> dict[str, object]:
        """Complete metadata; bodies are exposed only through `get` paging."""
        return {
            "request_id": self.request_id,
            "seq": self.seq,
            "kind": self.kind,
            "tab_id": self.tab_id,
            "navigation_id": self.navigation_id,
            "method": self.method,
            "url": self.url,
            "final_url": self.final_url,
            "status": self.status,
            "resource_type": self.resource_type,
            "mime_type": self.mime_type,
            "request_headers": self.request_headers,
            "response_headers": self.response_headers,
            "request_header_list": [list(pair) for pair in self.request_header_list],
            "response_header_list": [list(pair) for pair in self.response_header_list],
            "request_bytes": self.request_bytes,
            "response_bytes": self.response_bytes,
            "response_body_bytes": self.response_body_bytes,
            "timing": dict(self.timing),
            "initiator": dict(self.initiator),
            "redirect_chain": [dict(item) for item in self.redirect_chain],
            "from_navigation": self.from_navigation,
            "failed": self.failed,
            "error": self.error,
            "intercepted": self.intercepted,
            "rule_id": self.rule_id,
            "frames": self.frames,
            "body_ref": self.response_body.ref,
            "body_bytes": self.response_body.size,
            "body_truncated": self.response_body.truncated,
            "body_available": self.response_body.available,
            "body_unavailable_reason": self.response_body.unavailable_reason,
        }


def header_object(pairs: Sequence[tuple[str, str]]) -> dict[str, str]:
    """Case-insensitive convenience object; duplicates joined, order preserved."""
    merged: dict[str, str] = {}
    for name, value in pairs:
        key = name.lower()
        merged[key] = f"{merged[key]}, {value}" if key in merged else value
    return merged


def websocket_key(url: str) -> str:
    """One key for a WS handshake: the ``ws``/``wss`` scheme maps onto HTTP.

    Chromium may report the handshake request as ``http(s)`` while the page
    ``websocket`` event carries ``ws(s)`` for the same socket; linking the two
    facts must not depend on which spelling the engine chose (T-866).
    """
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    scheme = {"ws": "http", "wss": "https"}.get(parts.scheme.lower(), parts.scheme)
    return urlunsplit((scheme, parts.netloc, parts.path, parts.query, ""))


def advance_epoch(epoch: int) -> int:
    """Advance the session-owned network epoch once; gaps are legal."""
    if isinstance(epoch, bool) or not isinstance(epoch, int) or not 0 <= epoch <= MAX_SEQ:
        raise PageHandError(
            ErrorCode.SCHEMA_INVALID,
            "network epoch must be a bounded non-negative integer",
            details={"param": "network_seq", "value": epoch},
        )
    value = epoch + 1
    if value > MAX_SEQ:
        raise PageHandError(
            ErrorCode.LIMIT_EXCEEDED,
            "network epoch is exhausted",
            details={"param": "network_seq", "max": MAX_SEQ},
        )
    return value


__all__ = [
    "KINDS",
    "MAX_SEQ",
    "MAX_STATUS",
    "MIN_STATUS",
    "RESOURCE_TYPES",
    "NetworkRecord",
    "advance_epoch",
    "header_object",
    "websocket_key",
]
