"""Memory schema store — process-only, session-isolated (durability=process)."""

from __future__ import annotations

from pagehand.domain.extraction import SchemaRecord


class MemorySchemaStore:
    def __init__(self) -> None:
        self._data: dict[str, dict[str, SchemaRecord]] = {}

    def get(self, session_id: str, name: str) -> SchemaRecord | None:
        return self._data.get(session_id, {}).get(name)

    def put(self, session_id: str, record: SchemaRecord) -> None:
        self._data.setdefault(session_id, {})[record.name] = record

    def list(self, session_id: str) -> list[SchemaRecord]:
        return sorted(self._data.get(session_id, {}).values(), key=lambda item: item.name)

    def delete(self, session_id: str, name: str) -> bool:
        bucket = self._data.get(session_id)
        if bucket is None or name not in bucket:
            return False
        del bucket[name]
        return True

    def clear(self, session_id: str) -> None:
        self._data.pop(session_id, None)
