"""SQLite StateVault — ciphertext-only profile_state rows in one transaction."""

from __future__ import annotations

import sqlite3

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.state import StateRecord


class SqliteStateVault:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def load(self, profile_id: str) -> StateRecord | None:
        row = self._connection.execute(
            "SELECT * FROM profile_state WHERE profile_id=?", (profile_id,)
        ).fetchone()
        if row is None:
            return None
        return StateRecord(
            profile_id=str(row["profile_id"]),
            version=int(row["version"]),
            nonce=bytes(row["nonce"]),
            ciphertext=bytes(row["ciphertext"]),
            aad=str(row["aad"]),
            updated_ms=int(row["updated_ms"]),
        )

    def save(
        self,
        *,
        profile_id: str,
        version: int,
        nonce: bytes,
        ciphertext: bytes,
        aad: str,
        now_ms: int,
    ) -> StateRecord:
        try:
            self._connection.execute("BEGIN IMMEDIATE")
            self._connection.execute(
                "INSERT INTO profile_state"
                "(profile_id, version, nonce, ciphertext, aad, updated_ms)"
                " VALUES (?,?,?,?,?,?)"
                " ON CONFLICT(profile_id) DO UPDATE SET"
                " version=excluded.version, nonce=excluded.nonce,"
                " ciphertext=excluded.ciphertext, aad=excluded.aad,"
                " updated_ms=excluded.updated_ms",
                (profile_id, version, nonce, ciphertext, aad, now_ms),
            )
            self._connection.execute("COMMIT")
        except sqlite3.IntegrityError as exc:
            self._rollback()
            raise PageHandError(
                ErrorCode.PROFILE_NOT_FOUND,
                "profile state references an absent profile",
                details={"profile_id": profile_id},
            ) from exc
        except sqlite3.Error as exc:
            self._rollback()
            raise PageHandError(
                ErrorCode.STATE_WRITE_FAILED,
                "profile state write failed; the previous checkpoint is kept",
                details={"profile_id": profile_id, "reason": type(exc).__name__},
            ) from exc
        record = self.load(profile_id)
        if record is None:
            raise PageHandError(
                ErrorCode.STATE_WRITE_FAILED,
                "profile state row was not readable after write",
                details={"profile_id": profile_id},
            )
        return record

    def delete(self, profile_id: str) -> None:
        self._connection.execute("DELETE FROM profile_state WHERE profile_id=?", (profile_id,))
        self._connection.commit()

    def close(self) -> None:
        """The vault shares the store connection; the store owns closing it."""
        return None

    def _rollback(self) -> None:
        try:
            self._connection.execute("ROLLBACK")
        except sqlite3.Error:
            # No transaction was open (BEGIN itself failed): nothing to roll back,
            # and the original named error below still reports the failure.
            return
