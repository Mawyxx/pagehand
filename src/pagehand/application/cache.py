"""Bounded snapshot cache — immutable raw pages, explicit TTL, LRU, single-flight."""

from __future__ import annotations

import asyncio
import hashlib
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Scroll, Viewport
from pagehand.ports.clock import Clock
from pagehand.ports.extractor import RawPage

TEXT_POLICY_HASH = hashlib.sha256(b"pagehand-text-policy-v1").hexdigest()[:16]

_HIT = "hit"
_MISS = "miss"
_EXPIRED = "expired"


@dataclass(frozen=True, slots=True)
class CacheKey:
    """One raw page truth: view budgets are applied after the hit, not in the key."""

    session_id: str
    tab_id: str
    revision_key: str
    viewport: Viewport
    scroll: Scroll
    include_hidden: bool
    text_policy_hash: str


@dataclass(slots=True)
class _Entry:
    raw: RawPage
    stored_ms: int


class SnapshotCache:
    """Process-only cache: bounded entries, TTL, LRU eviction, no stampede guard."""

    def __init__(self, clock: Clock, *, ttl_ms: int = 30_000, max_entries: int = 32) -> None:
        if ttl_ms < 1 or max_entries < 1:
            raise ValueError("ttl_ms and max_entries must be positive")
        self._clock = clock
        self._ttl_ms = ttl_ms
        self._max_entries = max_entries
        self._entries: OrderedDict[CacheKey, _Entry] = OrderedDict()

    def get(self, key: CacheKey) -> tuple[RawPage | None, str]:
        entry = self._entries.get(key)
        if entry is None:
            return None, _MISS
        if self._clock.now_ms() - entry.stored_ms >= self._ttl_ms:
            del self._entries[key]
            return None, _EXPIRED
        self._entries.move_to_end(key)
        return entry.raw, _HIT

    def put(self, key: CacheKey, raw: RawPage) -> None:
        if key in self._entries:
            del self._entries[key]
        self._entries[key] = _Entry(raw=raw, stored_ms=self._clock.now_ms())
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def __len__(self) -> int:
        return len(self._entries)


@dataclass(slots=True)
class _Flight:
    event: asyncio.Event
    raw: RawPage | None = None
    error: BaseException | None = None


class SingleFlight:
    """One extraction per identical cache key; followers await the same result."""

    def __init__(self) -> None:
        self._flights: dict[CacheKey, _Flight] = {}

    async def run(
        self,
        key: CacheKey,
        factory: Callable[[], Awaitable[RawPage]],
    ) -> tuple[RawPage, bool]:
        existing = self._flights.get(key)
        if existing is not None:
            await existing.event.wait()
            if existing.error is not None:
                raise existing.error
            if existing.raw is None:
                raise PageHandError(
                    ErrorCode.INTERNAL_ERROR,
                    "single-flight leader produced no page",
                )
            return existing.raw, False
        flight = _Flight(event=asyncio.Event())
        self._flights[key] = flight
        try:
            raw = await factory()
            flight.raw = raw
            return raw, True
        except BaseException as exc:
            flight.error = exc
            raise
        finally:
            self._flights.pop(key, None)
            flight.event.set()


@dataclass(frozen=True, slots=True)
class ExtractionKey:
    """T-364: one key per (session, tab, revision, schema, root, frame)."""

    session_id: str
    tab_id: str
    revision: str
    schema_hash: str
    root: str
    frame_id: str


class ExtractionCache:
    """Bounded result cache; the revision is the TTL, so no clock is needed."""

    def __init__(self, max_entries: int = 32) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be positive")
        self._max_entries = max_entries
        self._entries: OrderedDict[ExtractionKey, dict[str, object]] = OrderedDict()

    def get(self, key: ExtractionKey) -> dict[str, object] | None:
        result = self._entries.get(key)
        if result is None:
            return None
        self._entries.move_to_end(key)
        return result

    def put(self, key: ExtractionKey, result: dict[str, object]) -> None:
        if key in self._entries:
            del self._entries[key]
        self._entries[key] = result
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def clear(self) -> None:
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)
