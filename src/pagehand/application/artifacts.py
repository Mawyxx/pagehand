"""Artifact service — the only place a large collection becomes a manifest."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path

from pagehand.application.secure_file import SecureFileGuard
from pagehand.domain.bounds import Bounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.redact import apply as redact
from pagehand.domain.secure_file import FileKind
from pagehand.ports.artifacts import ArtifactStore
from pagehand.ports.secure_file import FileSecurity

_SAFE = re.compile(r"[^A-Za-z0-9_.-]+")


class ArtifactService:
    """Compose lazily: no I/O happens until a caller actually overflows."""

    def __init__(
        self,
        store: ArtifactStore,
        bounds: Bounds | None = None,
        *,
        guard: SecureFileGuard | None = None,
    ) -> None:
        self._store = store
        self._bounds = bounds or Bounds()
        self._guard = guard

    def security_facts(self) -> FileSecurity:
        return self._store.security_facts()

    def delete(self, name: str) -> dict[str, object]:
        return {"deleted": self._store.delete(name), "name": name}

    def purge(self, *, now_ms: int, retention_ms: int) -> dict[str, object]:
        removed = self._store.purge(older_than_ms=retention_ms, now_ms=now_ms)
        return {
            "removed": removed,
            "retention_ms": retention_ms,
            "durability": "process",
        }

    def manifest(
        self,
        name: str,
        rows: Sequence[Mapping[str, object]],
    ) -> dict[str, object]:
        if len(rows) > self._bounds.collect_items_max:
            raise PageHandError(
                ErrorCode.ARTIFACT_TOO_LARGE,
                "artifact row count exceeds the cap",
                details={"rows": len(rows), "max": self._bounds.collect_items_max},
            )
        safe = _SAFE.sub("-", name).strip("-.") or "artifact"
        sanitized = [redact(dict(row)) for row in rows]
        ref = self._store.write(f"{safe}.ndjson", sanitized)
        if self._guard is not None:
            self._guard.prove(Path(ref.path), FileKind.FILE)
        return {
            "path": ref.path,
            "bytes": ref.bytes,
            "sha256": ref.sha256,
            "rows": ref.rows,
            "durability": "process",
        }
