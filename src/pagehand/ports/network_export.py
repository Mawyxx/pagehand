"""Network export sink port — a jailed local writer for HAR/NDJSON artifacts.

The exporter owns record iteration and byte bounds; the adapter owns the path
jail, ``0600``, atomic replacement and the digest. There is deliberately no
upload method: export is local-only (NETWORK §8, T-894).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from pagehand.domain.network_retention import PurgeReport
from pagehand.ports.secure_file import FileSecurity


@dataclass(frozen=True, slots=True)
class NetworkExportRef:
    path: str
    bytes: int
    sha256: str


class NetworkExportSink(Protocol):
    def security_facts(self) -> FileSecurity: ...

    def write(self, name: str, chunks: Iterable[bytes]) -> NetworkExportRef: ...

    def purge(
        self,
        *,
        older_than_ms: int,
        now_ms: int,
        max_bytes: int | None = None,
    ) -> PurgeReport: ...

    def delete(self, name: str) -> bool: ...


__all__ = ["NetworkExportRef", "NetworkExportSink"]
