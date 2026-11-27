"""In-memory artifact store — port double with no filesystem I/O."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence

from pagehand.ports.artifacts import ArtifactRef
from pagehand.ports.secure_file import FileSecurity


class InMemoryArtifactStore:
    def __init__(self) -> None:
        self.writes: list[tuple[str, list[dict[str, object]]]] = []
        self.rows: list[dict[str, object]] = []

    def security_facts(self) -> FileSecurity:
        """A port double reports a process-memory fact, never a real OS mode."""
        return FileSecurity(
            mechanism="memory",
            requested=0o600,
            verified=True,
            mode=None,
            aces=(),
        )

    def write(self, name: str, rows: Sequence[Mapping[str, object]]) -> ArtifactRef:
        copied = [dict(row) for row in rows]
        self.writes.append((name, copied))
        self.rows.extend(copied)
        body = "\n".join(json.dumps(row, sort_keys=True) for row in copied)
        return ArtifactRef(
            path=f"memory://{name}",
            bytes=len(body.encode("utf-8")),
            sha256=hashlib.sha256(body.encode("utf-8")).hexdigest(),
            rows=len(copied),
        )

    def delete(self, name: str) -> bool:
        for index, (stored, _) in enumerate(self.writes):
            if stored == name:
                self.writes.pop(index)
                return True
        return False

    def purge(self, *, older_than_ms: int, now_ms: int) -> int:
        del older_than_ms, now_ms
        removed = len(self.writes)
        self.writes.clear()
        self.rows.clear()
        return removed
