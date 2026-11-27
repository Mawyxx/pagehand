"""Artifact port — NDJSON storage for large bounded collections."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from pagehand.ports.secure_file import FileSecurity


@dataclass(frozen=True, slots=True)
class ArtifactRef:
    path: str
    bytes: int
    sha256: str
    rows: int


class ArtifactStore(Protocol):
    def write(self, name: str, rows: Sequence[Mapping[str, object]]) -> ArtifactRef: ...

    def delete(self, name: str) -> bool: ...

    def purge(self, *, older_than_ms: int, now_ms: int) -> int: ...

    def security_facts(self) -> FileSecurity: ...
