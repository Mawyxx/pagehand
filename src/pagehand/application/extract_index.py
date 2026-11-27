"""ExtractionIndex — deterministic `ex_` ids mapped to a selector/frame/revision."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from pagehand.domain.errors import ErrorCode, PageHandError


@dataclass(frozen=True, slots=True)
class IndexEntry:
    element_id: str
    selector: str
    frame_id: str
    revision: str


class ExtractionIndex:
    """Bounded map; an id from another revision is a named stale error (K6)."""

    def __init__(self, max_entries: int = 50_000) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be positive")
        self._max_entries = max_entries
        self._entries: dict[str, IndexEntry] = {}

    def register(self, entries: Iterable[IndexEntry]) -> None:
        for entry in entries:
            self._entries[entry.element_id] = entry
        while len(self._entries) > self._max_entries:
            self._entries.pop(next(iter(self._entries)))

    def lookup(self, element_id: str, *, revision: str) -> IndexEntry:
        entry = self._entries.get(element_id)
        if entry is None:
            raise PageHandError(
                ErrorCode.SNAPSHOT_STALE,
                "extracted element id is not indexed",
                details={"element_id": element_id},
            )
        if entry.revision != revision:
            raise PageHandError(
                ErrorCode.SNAPSHOT_STALE,
                "extracted element id belongs to an older page revision",
                details={"element_id": element_id, "revision": entry.revision, "current": revision},
            )
        return entry

    def verify(self, element_ids: Iterable[str], *, revision: str) -> None:
        for element_id in element_ids:
            self.lookup(element_id, revision=revision)

    def clear(self) -> None:
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)
