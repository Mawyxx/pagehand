"""Secure-file port — prove at-rest protection of a path before it is published.

One outbound port for every filesystem writer. The adapter owns the OS mechanism
(POSIX mode bits or a Windows protected DACL); the application owns the policy and
the decision to publish. A caller never receives a path whose protection has not
been read back and verified.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from pagehand.domain.secure_file import FileKind


@dataclass(frozen=True, slots=True)
class FileSecurity:
    """Read-back facts: what was requested, what the OS reports, and the verdict."""

    mechanism: str
    requested: int
    verified: bool
    mode: int | None
    aces: tuple[str, ...]
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class BackendFacts:
    """Capability probe: a missing backend is a fail-closed condition, not a fallback."""

    mechanism: str
    available: bool
    detail: str


class SecureFile(Protocol):
    def harden(self, path: Path, kind: FileKind) -> FileSecurity: ...

    def verify(self, path: Path) -> FileSecurity: ...

    def facts(self) -> BackendFacts: ...


__all__ = ["BackendFacts", "FileSecurity", "SecureFile"]
