"""Schema registry — per-session save/get/list/delete with content hashing."""

from __future__ import annotations

from pagehand.application.session import Session
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.extraction import ExtractSchema, SchemaRecord, parse_schema
from pagehand.ports.clock import Clock
from pagehand.ports.schemas import SchemaStore


class SchemaRegistry:
    """Version rules: same content keeps the version, changed content increments."""

    def __init__(self, store: SchemaStore, clock: Clock) -> None:
        self._store = store
        self._clock = clock

    def save(
        self,
        session: Session,
        name: str | None,
        raw: dict[str, object],
    ) -> SchemaRecord:
        document = dict(raw)
        resolved = name or document.get("name")
        if not isinstance(resolved, str) or not resolved:
            raise PageHandError(ErrorCode.SCHEMA_INVALID, "schema name is required")
        document["name"] = resolved
        parsed = parse_schema(document)
        existing = self._store.get(session.session_id, resolved)
        version = 1 if existing is None else existing.version
        if existing is not None and existing.schema_hash != parsed.schema_hash:
            version = existing.version + 1
        record = SchemaRecord(
            name=resolved,
            schema_hash=parsed.schema_hash,
            version=version,
            schema=parsed.to_dict(),
            saved_ms=self._clock.now_ms(),
        )
        self._store.put(session.session_id, record)
        return record

    def get(self, session: Session, name: str) -> SchemaRecord:
        record = self._store.get(session.session_id, name)
        if record is None:
            raise PageHandError(
                ErrorCode.SCHEMA_NOT_FOUND,
                "schema not found",
                details={"name": name},
            )
        return record

    def resolve(
        self,
        session: Session,
        name: str,
        *,
        include_sensitive: bool | None = None,
    ) -> tuple[ExtractSchema, SchemaRecord]:
        record = self.get(session, name)
        schema = parse_schema(record.schema, include_sensitive=include_sensitive)
        return schema, record

    def list(self, session: Session) -> list[dict[str, object]]:
        return [record.summary() for record in self._store.list(session.session_id)]

    def delete(self, session: Session, name: str) -> bool:
        if not self._store.delete(session.session_id, name):
            raise PageHandError(
                ErrorCode.SCHEMA_NOT_FOUND,
                "schema not found",
                details={"name": name},
            )
        return True

    def clear(self, session: Session) -> None:
        self._store.clear(session.session_id)
