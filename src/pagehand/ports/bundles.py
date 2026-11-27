"""Bundle store port — jailed, private file IO for encrypted state bundles."""

from __future__ import annotations

from typing import Protocol


class BundleStore(Protocol):
    def write(self, name: str, data: bytes) -> str: ...

    def read(self, ref: str) -> bytes: ...
