"""SQLite connection owner — WAL, full sync, FK on, verified private paths."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from pagehand.adapters.fs.secure_file import default_secure_file
from pagehand.domain.secure_file import DIR_MODE, FILE_MODE, FileKind, permission_unverified
from pagehand.ports.secure_file import SecureFile

BUSY_TIMEOUT_MS = 5_000
_WAL_LOCK = threading.Lock()


def connect(
    path: Path,
    *,
    busy_timeout_ms: int = BUSY_TIMEOUT_MS,
    secure: SecureFile | None = None,
) -> sqlite3.Connection:
    memory = str(path) == ":memory:"
    backend = None if memory else (secure or default_secure_file())
    if backend is not None:
        if not path.parent.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            backend.harden(path.parent, FileKind.DIR)
        if not path.exists():
            backend.harden(path, FileKind.FILE)
        _precreate_sidecars(path, backend)
    connection = sqlite3.connect(path, timeout=busy_timeout_ms / 1_000, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        _enable_wal(connection)
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA foreign_keys=ON")
        if backend is not None:
            _harden_sidecars(path, backend)
            _require_private(path, backend)
    except BaseException:
        connection.close()
        raise
    return connection


_SIDECARS = ("-wal", "-shm", "-journal")


def _precreate_sidecars(path: Path, secure: SecureFile) -> None:
    """Create every SQLite sidecar 0600 before the engine can write a byte."""
    for suffix in _SIDECARS:
        secure.harden(Path(f"{path}{suffix}"), FileKind.FILE)


def _harden_sidecars(path: Path, secure: SecureFile) -> None:
    """WAL/SHM/journal files are SQLite-owned writers; they must stay private."""
    for suffix in _SIDECARS:
        sidecar = Path(f"{path}{suffix}")
        if sidecar.exists():
            secure.harden(sidecar, FileKind.FILE)
            security = secure.verify(sidecar)
            if not security.verified:
                raise permission_unverified(
                    security.reason or "database sidecar protection is unproven",
                    path=str(sidecar),
                )


def _require_private(path: Path, secure: SecureFile) -> None:
    """A database file whose mode/DACL cannot be proven is not opened further."""
    security = secure.verify(path)
    if security.verified:
        return
    raise permission_unverified(
        security.reason or "database protection is unproven", path=str(path)
    )


def _enable_wal(connection: sqlite3.Connection) -> None:
    """journal_mode needs an exclusive lock; serialize the switch in-process."""
    with _WAL_LOCK:
        connection.execute("PRAGMA journal_mode=WAL")


def open_database(path: Path, *, now_ms: int) -> sqlite3.Connection:
    """Connect and bring the schema to the latest version; close on failure."""
    from pagehand.adapters.sqlite.migrate import apply

    connection = connect(path)
    try:
        apply(connection, now_ms=now_ms)
    except BaseException:
        connection.close()
        raise
    return connection


def user_version(connection: sqlite3.Connection) -> int:
    row = connection.execute("PRAGMA user_version").fetchone()
    return int(row[0]) if row is not None else 0


__all__ = ["BUSY_TIMEOUT_MS", "DIR_MODE", "FILE_MODE", "connect", "open_database", "user_version"]
