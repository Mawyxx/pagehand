"""Durable dispatch store port — one row per claim, value-free."""

from __future__ import annotations

from typing import Protocol

from pagehand.domain.dispatch import DispatchRecord


class DispatchStore(Protocol):
    def load_all(self) -> tuple[DispatchRecord, ...]: ...

    def load_by_key(self, key: str) -> DispatchRecord | None: ...

    def save(self, record: DispatchRecord) -> None: ...

    def delete(self, dispatch_id: str) -> None: ...


__all__ = ["DispatchStore"]
