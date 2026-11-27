"""SQLite dispatch store — durable, value-free claims behind `DispatchStore`.

Why: a crash after a claim must not allow a second POST after restart. The
partial unique index allows a released key to be reused while the tombstone
stays queryable by dispatch id (ADR 0041/0050).
"""

from __future__ import annotations

import json
import sqlite3

from pagehand.domain.dispatch import DispatchRecord
from pagehand.domain.errors import ErrorCode, PageHandError

_CORRUPT = "dispatch row is corrupt"


class SqliteDispatchStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def load_all(self) -> tuple[DispatchRecord, ...]:
        rows = self._connection.execute("SELECT * FROM dispatch_log").fetchall()
        return tuple(_record(row) for row in rows)

    def load_by_key(self, key: str) -> DispatchRecord | None:
        row = self._connection.execute(
            "SELECT * FROM dispatch_log WHERE key=? AND state != 'released'", (key,)
        ).fetchone()
        return None if row is None else _record(row)

    def save(self, record: DispatchRecord) -> None:
        try:
            self._connection.execute(
                "INSERT INTO dispatch_log"
                "(dispatch_id, key, digest, session_id, state, outcome, dispatched,"
                " revision_before, revision_after, diff_json, created_ms, updated_ms)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(dispatch_id) DO UPDATE SET"
                " state=excluded.state, outcome=excluded.outcome,"
                " dispatched=excluded.dispatched, revision_after=excluded.revision_after,"
                " diff_json=excluded.diff_json, updated_ms=excluded.updated_ms",
                (
                    record.dispatch_id,
                    record.key,
                    record.digest,
                    record.session_id,
                    record.state,
                    record.outcome,
                    int(record.dispatched),
                    record.revision_before,
                    record.revision_after,
                    json.dumps(record.diff, sort_keys=True),
                    record.created_ms,
                    record.updated_ms,
                ),
            )
            self._connection.commit()
        except sqlite3.IntegrityError as exc:
            raise PageHandError(
                ErrorCode.IDEMPOTENCY_CONFLICT,
                "another writer already owns this idempotency key",
                details={"key": record.key, "dispatch_id": record.dispatch_id},
            ) from exc

    def delete(self, dispatch_id: str) -> None:
        self._connection.execute("DELETE FROM dispatch_log WHERE dispatch_id=?", (dispatch_id,))
        self._connection.commit()


def _record(row: sqlite3.Row) -> DispatchRecord:
    try:
        diff = json.loads(str(row["diff_json"] or "{}"))
    except ValueError as exc:
        raise PageHandError(
            ErrorCode.INTERNAL_ERROR, _CORRUPT, details={"field": "diff_json"}
        ) from exc
    if not isinstance(diff, dict):
        raise PageHandError(ErrorCode.INTERNAL_ERROR, _CORRUPT, details={"field": "diff_json"})
    return DispatchRecord(
        dispatch_id=str(row["dispatch_id"]),
        key=str(row["key"]),
        digest=str(row["digest"]),
        session_id=str(row["session_id"]),
        state=str(row["state"]),
        outcome=None if row["outcome"] is None else str(row["outcome"]),
        dispatched=bool(row["dispatched"]),
        revision_before=None if row["revision_before"] is None else str(row["revision_before"]),
        revision_after=None if row["revision_after"] is None else str(row["revision_after"]),
        diff={str(key): int(value) for key, value in diff.items()},
        created_ms=int(row["created_ms"]),
        updated_ms=int(row["updated_ms"]),
    )


__all__ = ["SqliteDispatchStore"]
