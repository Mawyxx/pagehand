"""Page events — one bounded ring, one sequence, metadata only.

Why: push (subscription) and pull (`page_read(mode=events)`) must agree on the
same sequence and kinds (A39); a lost gap must be named, never silent (A10).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import StrEnum

from pagehand.domain.cursor_token import MAX_CURSOR_CHARS, decode_token, encode_token
from pagehand.domain.errors import ErrorCode, PageHandError

DEFAULT_CAPACITY = 2_000
MAX_CAPACITY = 10_000
DEFAULT_SETTLE_MS = 400
# Public compatibility name; the envelope length is owned by cursor_token.
MAX_EVENT_CURSOR_CHARS = MAX_CURSOR_CHARS


class EventKind(StrEnum):
    NAVIGATION = "navigation"
    DOM_MUTATION = "dom_mutation"
    CONSOLE = "console"
    REQUEST = "request"
    RESPONSE = "response"
    PAGE_ERROR = "page_error"
    ACTION = "action"
    DOWNLOAD = "download"


@dataclass(frozen=True, slots=True)
class PageEvent:
    """One immutable event; `seq` is assigned exactly once when appended."""

    seq: int
    kind: EventKind
    at_ms: int
    payload: dict[str, object]

    def to_dict(self) -> dict[str, object]:
        return {
            "seq": self.seq,
            "kind": self.kind.value,
            "at_ms": self.at_ms,
            "payload": dict(self.payload),
        }


@dataclass(frozen=True, slots=True)
class EventCursor:
    """Opaque position: the last sequence a reader has seen."""

    seq: int

    def encode(self) -> str:
        return encode_token({"s": self.seq})

    @classmethod
    def decode(cls, value: str) -> EventCursor:
        data = decode_token(value, max_chars=MAX_EVENT_CURSOR_CHARS)
        if data is not None:
            seq = data.get("s")
            if not isinstance(seq, bool) and isinstance(seq, int) and seq >= 0:
                return cls(seq=seq)
        raise PageHandError(
            ErrorCode.CURSOR_INVALID,
            "event cursor is invalid",
            details={"cursor": str(value)[:120]},
        )


@dataclass(frozen=True, slots=True)
class _Pending:
    payload: dict[str, object]
    at_ms: int


class EventRing:
    """Bounded per-tab ring with deterministic `dom_mutation` coalescing."""

    def __init__(
        self,
        *,
        capacity: int = DEFAULT_CAPACITY,
        settle_ms: int = DEFAULT_SETTLE_MS,
    ) -> None:
        if capacity < 1 or capacity > MAX_CAPACITY:
            raise ValueError("capacity must be within 1..10000")
        if settle_ms < 0:
            raise ValueError("settle_ms must be non-negative")
        self._capacity = capacity
        self._settle_ms = settle_ms
        self._events: deque[PageEvent] = deque(maxlen=capacity)
        self._next_seq = 0
        self._pending: _Pending | None = None

    @property
    def oldest_seq(self) -> int:
        return self._events[0].seq if self._events else self._next_seq + 1

    @property
    def latest_seq(self) -> int:
        return self._events[-1].seq if self._events else self._next_seq

    @property
    def capacity(self) -> int:
        return self._capacity

    @property
    def settle_ms(self) -> int:
        return self._settle_ms

    def __len__(self) -> int:
        return len(self._events)

    def append(self, kind: EventKind, payload: dict[str, object], at_ms: int) -> PageEvent | None:
        """Append one event; a coalesced `dom_mutation` returns None until flush."""
        if kind is EventKind.DOM_MUTATION:
            self._merge_dom(payload, at_ms)
            return None
        self.flush()
        return self._append_now(kind, payload, at_ms)

    def flush(self) -> PageEvent | None:
        """Emit the buffered DOM mutation, assigning its sequence exactly once."""
        pending = self._pending
        if pending is None:
            return None
        self._pending = None
        return self._append_now(EventKind.DOM_MUTATION, pending.payload, pending.at_ms)

    def pull(
        self,
        cursor: int | None,
        limit: int,
        at_ms: int,
        *,
        flush: bool = True,
    ) -> tuple[PageEvent, ...]:
        """Return events after `cursor`, newest lookups bounded by `limit`."""
        if flush:
            self.flush()
        self._check_cursor(cursor)
        if not self._events:
            return ()
        after = cursor or 0
        selected = [event for event in self._events if event.seq > after]
        return tuple(selected[:limit])

    def _merge_dom(self, payload: dict[str, object], at_ms: int) -> None:
        if self._pending is None:
            merged = dict(payload)
            merged.setdefault("count", 1)
            self._pending = _Pending(payload=merged, at_ms=at_ms)
            return
        merged = dict(self._pending.payload)
        previous = merged.get("count", 1)
        merged["count"] = (previous if isinstance(previous, int) else 1) + 1
        for key, value in payload.items():
            if key != "count":
                merged[key] = value
        self._pending = _Pending(payload=merged, at_ms=at_ms)

    def _append_now(self, kind: EventKind, payload: dict[str, object], at_ms: int) -> PageEvent:
        self._next_seq += 1
        event = PageEvent(seq=self._next_seq, kind=kind, at_ms=at_ms, payload=dict(payload))
        self._events.append(event)
        return event

    def _check_cursor(self, cursor: int | None) -> None:
        if cursor is None or cursor == 0:
            return
        if cursor < 0 or cursor > self._next_seq:
            raise PageHandError(
                ErrorCode.CURSOR_INVALID,
                "event cursor is outside the ring",
                details={"cursor_seq": cursor, "oldest_seq": self.oldest_seq},
            )
        if self._events and cursor < self.oldest_seq - 1:
            raise PageHandError(
                ErrorCode.CURSOR_INVALID,
                "event cursor is older than the retained ring",
                details={"cursor_seq": cursor, "oldest_seq": self.oldest_seq},
            )
