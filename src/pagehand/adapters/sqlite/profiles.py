"""SQLite ProfileStore — parameterized SQL only, lifecycle rows and wrapped DEKs."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from pagehand.adapters.sqlite.db import open_database
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.profile import Lifecycle, Profile
from pagehand.ports.profiles import WrappedKey


class SqliteProfileStore:
    def __init__(self, path: Path, *, now_ms: int) -> None:
        self._path = path
        self._connection = open_database(path, now_ms=now_ms)

    @property
    def connection(self) -> sqlite3.Connection:
        return self._connection

    def ensure(self, *, profile_id: str, name: str, now_ms: int) -> Profile:
        self._connection.execute(
            "INSERT OR IGNORE INTO profiles"
            "(profile_id, name, lifecycle, created_ms, updated_ms) VALUES (?,?,?,?,?)",
            (profile_id, name, Lifecycle.CREATED.value, now_ms, now_ms),
        )
        self._connection.commit()
        existing = self.by_name(name)
        if existing is not None:
            return existing
        owner = self._find("profile_id", profile_id)
        if owner is not None:
            raise PageHandError(
                ErrorCode.PROFILE_CONFLICT,
                "profile id is bound to a different name",
                details={"profile_id": profile_id, "name": name},
            )
        raise PageHandError(
            ErrorCode.PROFILE_CONFLICT,
            "profile could not be ensured",
            details={"profile_id": profile_id, "name": name},
        )

    def get(self, profile_id: str) -> Profile:
        profile = self._find("profile_id", profile_id)
        if profile is None:
            raise PageHandError(
                ErrorCode.PROFILE_NOT_FOUND,
                "profile not found",
                details={"profile_id": profile_id},
            )
        return profile

    def by_name(self, name: str) -> Profile | None:
        return self._find("name", name)

    def list(self) -> list[Profile]:
        rows = self._connection.execute(
            "SELECT * FROM profiles WHERE lifecycle != ? ORDER BY name",
            (Lifecycle.DELETED.value,),
        ).fetchall()
        return [_profile(row) for row in rows]

    def save(self, profile: Profile) -> Profile:
        cursor = self._connection.execute(
            "UPDATE profiles SET lifecycle=?, updated_ms=?, archived_ms=?, auth_epoch=?"
            " WHERE profile_id=?",
            (
                profile.lifecycle.value,
                profile.updated_ms,
                profile.archived_ms,
                profile.auth_epoch,
                profile.profile_id,
            ),
        )
        self._connection.commit()
        if cursor.rowcount == 0:
            raise PageHandError(
                ErrorCode.PROFILE_NOT_FOUND,
                "profile not found",
                details={"profile_id": profile.profile_id},
            )
        return self.get(profile.profile_id)

    def save_key(
        self,
        *,
        profile_id: str,
        key_id: str,
        wrapped: bytes,
        alg: str,
        now_ms: int,
    ) -> WrappedKey:
        self.get(profile_id)
        existing = self.load_key(profile_id)
        created = now_ms if existing is None else existing.created_ms
        try:
            self._connection.execute(
                "INSERT INTO profile_keys"
                "(profile_id, key_id, wrapped_dek, alg, created_ms, rotated_ms)"
                " VALUES (?,?,?,?,?,?)"
                " ON CONFLICT(profile_id) DO UPDATE SET"
                " key_id=excluded.key_id, wrapped_dek=excluded.wrapped_dek,"
                " alg=excluded.alg, rotated_ms=excluded.rotated_ms",
                (profile_id, key_id, wrapped, alg, created, now_ms),
            )
            self._connection.commit()
        except sqlite3.IntegrityError as exc:
            raise PageHandError(
                ErrorCode.PROFILE_NOT_FOUND,
                "profile key references an absent profile",
                details={"profile_id": profile_id},
            ) from exc
        record = self.load_key(profile_id)
        if record is None:
            raise PageHandError(
                ErrorCode.INTERNAL_ERROR,
                "profile key row was not readable after write",
                details={"profile_id": profile_id},
            )
        return record

    def load_key(self, profile_id: str) -> WrappedKey | None:
        row = self._connection.execute(
            "SELECT * FROM profile_keys WHERE profile_id=?", (profile_id,)
        ).fetchone()
        if row is None:
            return None
        return WrappedKey(
            profile_id=str(row["profile_id"]),
            key_id=str(row["key_id"]),
            wrapped=bytes(row["wrapped_dek"]),
            alg=str(row["alg"]),
            created_ms=int(row["created_ms"]),
            rotated_ms=int(row["rotated_ms"]),
        )

    def purge(self, profile_id: str) -> bool:
        """Hard delete the profile row; FK ON DELETE CASCADE removes keys/state."""
        try:
            self._connection.execute("DELETE FROM profile_state WHERE profile_id=?", (profile_id,))
            self._connection.execute("DELETE FROM profile_keys WHERE profile_id=?", (profile_id,))
            self._connection.execute(
                "DELETE FROM session_manifests WHERE profile_id=?", (profile_id,)
            )
            cursor = self._connection.execute(
                "DELETE FROM profiles WHERE profile_id=?", (profile_id,)
            )
            self._connection.commit()
        except sqlite3.Error as exc:
            self._connection.rollback()
            raise PageHandError(
                ErrorCode.STATE_WRITE_FAILED,
                "profile purge failed",
                details={"profile_id": profile_id, "reason": type(exc).__name__},
            ) from exc
        return cursor.rowcount > 0

    def purge_data(self, profile_id: str) -> None:
        """Delete state/key/manifest rows, keep the lifecycle row as a tombstone."""
        try:
            self._connection.execute("DELETE FROM profile_state WHERE profile_id=?", (profile_id,))
            self._connection.execute("DELETE FROM profile_keys WHERE profile_id=?", (profile_id,))
            self._connection.execute(
                "DELETE FROM session_manifests WHERE profile_id=?", (profile_id,)
            )
            self._connection.commit()
        except sqlite3.Error as exc:
            self._connection.rollback()
            raise PageHandError(
                ErrorCode.STATE_WRITE_FAILED,
                "profile data purge failed",
                details={"profile_id": profile_id, "reason": type(exc).__name__},
            ) from exc

    def insert_manifest(
        self, *, session_id: str, profile_id: str, manifest: bytes, now_ms: int
    ) -> None:
        try:
            self._connection.execute(
                "INSERT INTO session_manifests"
                "(session_id, profile_id, manifest, created_ms, updated_ms)"
                " VALUES (?,?,?,?,?)",
                (session_id, profile_id, manifest, now_ms, now_ms),
            )
            self._connection.commit()
        except sqlite3.IntegrityError as exc:
            raise PageHandError(
                ErrorCode.PROFILE_NOT_FOUND,
                "session manifest references an absent profile",
                details={"profile_id": profile_id},
            ) from exc

    def close(self) -> None:
        self._connection.close()

    def _find(self, column: str, value: str) -> Profile | None:
        if column == "profile_id":
            row = self._connection.execute(
                "SELECT * FROM profiles WHERE profile_id=?", (value,)
            ).fetchone()
        elif column == "name":
            row = self._connection.execute(
                "SELECT * FROM profiles WHERE name=?", (value,)
            ).fetchone()
        else:
            raise PageHandError(ErrorCode.INTERNAL_ERROR, "unsupported profile lookup")
        return None if row is None else _profile(row)


def _profile(row: sqlite3.Row) -> Profile:
    archived = row["archived_ms"]
    return Profile(
        profile_id=str(row["profile_id"]),
        name=str(row["name"]),
        lifecycle=Lifecycle(str(row["lifecycle"])),
        created_ms=int(row["created_ms"]),
        updated_ms=int(row["updated_ms"]),
        archived_ms=None if archived is None else int(archived),
        auth_epoch=int(row["auth_epoch"]),
    )
