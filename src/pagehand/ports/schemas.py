"""Schema registry port — per-session storage of validated extraction schemas."""

from __future__ import annotations

from typing import Protocol

from pagehand.domain.extraction import SchemaRecord


class SchemaStore(Protocol):
    def get(self, session_id: str, name: str) -> SchemaRecord | None: ...

    def put(self, session_id: str, record: SchemaRecord) -> None: ...

    def list(self, session_id: str) -> list[SchemaRecord]: ...

    def delete(self, session_id: str, name: str) -> bool: ...

    def clear(self, session_id: str) -> None: ...
