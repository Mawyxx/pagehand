"""Versioned SQL migrations — the only place DDL is allowed to run."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path

from pagehand.adapters.sqlite.db import user_version
from pagehand.domain.errors import ErrorCode, PageHandError

MIGRATIONS = Path(__file__).with_name("migrations")
_NAME = re.compile(r"^(\d{3})_([A-Za-z0-9_-]+)\.sql$")


def migration_files(directory: Path | None = None) -> list[tuple[int, Path]]:
    base = MIGRATIONS if directory is None else directory
    found: list[tuple[int, Path]] = []
    for path in sorted(base.glob("*.sql")):
        match = _NAME.fullmatch(path.name)
        if match is None:
            raise PageHandError(
                ErrorCode.DB_SCHEMA_UNSUPPORTED,
                "migration file name is not versioned",
                details={"file": path.name},
            )
        found.append((int(match.group(1)), path))
    if not found:
        raise PageHandError(ErrorCode.DB_SCHEMA_UNSUPPORTED, "no migrations found")
    versions = [version for version, _ in found]
    if versions != sorted(set(versions)):
        raise PageHandError(
            ErrorCode.DB_SCHEMA_UNSUPPORTED,
            "migration versions are duplicated or unordered",
            details={"versions": versions},
        )
    return found


def latest_version() -> int:
    return migration_files()[-1][0]


def _checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _table_exists(connection: sqlite3.Connection, name: str) -> bool:
    row = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _statements(sql: str) -> list[str]:
    cleaned = "\n".join(line for line in sql.splitlines() if not line.strip().startswith("--"))
    return [part.strip() for part in cleaned.split(";") if part.strip()]


def _recorded(connection: sqlite3.Connection) -> dict[int, str]:
    if not _table_exists(connection, "schema_migrations"):
        return {}
    rows = connection.execute("SELECT version, checksum FROM schema_migrations").fetchall()
    return {int(row["version"]): str(row["checksum"]) for row in rows}


def apply(connection: sqlite3.Connection, *, now_ms: int) -> int:
    files = migration_files()
    latest = files[-1][0]
    current = user_version(connection)
    if current > latest:
        raise PageHandError(
            ErrorCode.DB_SCHEMA_UNSUPPORTED,
            "database schema is newer than this build",
            details={"user_version": current, "supported": latest},
        )
    recorded = _recorded(connection)
    for version, path in files:
        checksum = _checksum(path)
        if version in recorded:
            if recorded[version] != checksum:
                raise PageHandError(
                    ErrorCode.DB_SCHEMA_UNSUPPORTED,
                    "migration checksum changed after it was applied",
                    details={"version": version, "file": path.name},
                )
            continue
        if version <= current:
            continue
        _apply_one(connection, version, path, checksum, now_ms=now_ms)
        current = version
    final = user_version(connection)
    if final > latest:
        raise PageHandError(
            ErrorCode.DB_SCHEMA_UNSUPPORTED,
            "database user_version advanced past the known schema",
            details={"user_version": final, "supported": latest},
        )
    return final


def _apply_one(
    connection: sqlite3.Connection,
    version: int,
    path: Path,
    checksum: str,
    *,
    now_ms: int,
) -> None:
    sql = path.read_text(encoding="utf-8")
    try:
        connection.execute("BEGIN IMMEDIATE")
        for statement in _statements(sql):
            connection.execute(statement)
        connection.execute(
            "INSERT INTO schema_migrations(version, name, applied_ms, checksum) VALUES (?,?,?,?)",
            (version, path.name, now_ms, checksum),
        )
        connection.execute(f"PRAGMA user_version={int(version)}")
        connection.execute("COMMIT")
    except sqlite3.Error as exc:
        connection.execute("ROLLBACK")
        raise PageHandError(
            ErrorCode.DB_SCHEMA_UNSUPPORTED,
            "migration failed",
            details={"version": version, "file": path.name, "reason": str(exc)},
        ) from exc
