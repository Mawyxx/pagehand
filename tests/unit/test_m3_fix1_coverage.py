"""M3-FIX1 — error-branch coverage for the newly critical adapters."""

from __future__ import annotations

import base64
import sqlite3
from pathlib import Path

import pytest

from pagehand.adapters.crypto.backends import (
    EnvBackend,
    KeyringBackend,
    MasterBackend,
    decode_secret,
)
from pagehand.adapters.crypto.keys import EncryptedFileBackend
from pagehand.adapters.fs.secure_file import default_secure_file
from pagehand.adapters.sqlite import db as sqlite_db
from pagehand.adapters.sqlite import migrate
from pagehand.adapters.sqlite.dispatch import SqliteDispatchStore
from pagehand.adapters.sqlite.profiles import SqliteProfileStore
from pagehand.adapters.sqlite.state import SqliteStateVault
from pagehand.domain.dispatch import DispatchRecord
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.profile import Lifecycle, Profile
from pagehand.domain.secure_file import FileKind
from pagehand.ports.secure_file import BackendFacts, FileSecurity

_KEY = bytes(range(1, 33))
_SECRET = base64.urlsafe_b64encode(_KEY).decode()


def _error(exc: pytest.ExceptionInfo[PageHandError]) -> ErrorCode:
    return exc.value.code


def _record(key: str = "k1", dispatch_id: str = "d1") -> DispatchRecord:
    return DispatchRecord(
        dispatch_id=dispatch_id,
        key=key,
        digest="digest",
        session_id="s_1",
        state="claimed",
        outcome=None,
        dispatched=False,
        revision_before=None,
        revision_after=None,
        diff={},
        created_ms=1,
        updated_ms=1,
    )


def test_decode_secret_hex_and_base64_error_branches() -> None:
    assert decode_secret(_KEY.hex()) == _KEY
    assert len(decode_secret("z" * 64)) == 48
    with pytest.raises(PageHandError) as bad:
        decode_secret("a")
    assert _error(bad) == ErrorCode.CONFIG_INVALID


def test_master_backend_identity_and_truncated_wrap() -> None:
    backend = MasterBackend(_KEY, name="unit")
    assert backend.key_id == backend.key_id
    assert backend.available() is True
    assert backend.reason() == "available"
    with pytest.raises(PageHandError) as short:
        MasterBackend(b"short", name="unit")
    assert _error(short) == ErrorCode.KEY_MISMATCH
    with pytest.raises(PageHandError) as truncated:
        backend.unwrap(b"tiny", aad=b"a", key_id="k")
    assert _error(truncated) == ErrorCode.KEY_MISMATCH


def test_env_and_encrypted_file_reason_and_create_branches(tmp_path: Path) -> None:
    disabled = EnvBackend({})
    assert disabled.available() is False
    assert "DEV_KEYS" in disabled.reason()
    enabled = EnvBackend({"PAGEHAND_DEV_KEYS": "1", "PAGEHAND_MASTER_KEY": _SECRET})
    assert "development" in enabled.reason()

    backend = EncryptedFileBackend(tmp_path, {"PAGEHAND_MASTER_KEY": _SECRET})
    assert backend.key_id == backend.key_id
    assert backend.reason() == "available"
    assert backend.new_dek()
    wrapped = backend.wrap(b"x" * 32, aad=b"a")
    assert backend.unwrap(wrapped[1], aad=b"a", key_id=wrapped[0]) == b"x" * 32

    missing = EncryptedFileBackend(tmp_path / "missing", {})
    assert "PAGEHAND_MASTER_KEY" in missing.reason()

    corrupt = tmp_path / "corrupt"
    corrupt.mkdir()
    key_file = corrupt / "master.key.enc"
    key_file.write_bytes(b"x" * 40)
    default_secure_file().harden(key_file, FileKind.FILE)
    broken = EncryptedFileBackend(corrupt, {"PAGEHAND_MASTER_KEY": _SECRET})
    assert broken.available() is False
    assert "unreadable" in broken.reason()


def test_keyring_probe_branches_and_available_operations() -> None:
    invalid = KeyringBackend(lambda service, user: "a")
    assert invalid.available() is False
    assert "base64" in invalid.reason()
    wrong = KeyringBackend(lambda service, user: "c2hvcnQ=")
    assert wrong.available() is False
    good = KeyringBackend(lambda service, user: _SECRET)
    assert good.available() is True
    assert good.key_id == good.key_id
    assert good.new_dek()
    wrapped = good.wrap(b"y" * 32, aad=b"a")
    assert good.unwrap(wrapped[1], aad=b"a", key_id=wrapped[0]) == b"y" * 32


def test_encrypted_file_backend_fails_closed_on_unproven_file_protection(
    tmp_path: Path,
) -> None:
    class _Unverified:
        def facts(self) -> BackendFacts:
            return BackendFacts("posix_mode", True, "injected")

        def harden(self, path: Path, kind: FileKind) -> FileSecurity:
            return FileSecurity("posix_mode", 0o600, True, 0o600, ())

        def verify(self, path: Path) -> FileSecurity:
            return FileSecurity("posix_mode", 0o600, False, 0o644, (), "mode denied")

    class _Denied(_Unverified):
        def harden(self, path: Path, kind: FileKind) -> FileSecurity:
            raise PageHandError(ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED, "denied")

    unverified = EncryptedFileBackend(
        tmp_path / "unverified",
        {"PAGEHAND_MASTER_KEY": _SECRET},
        secure=_Unverified(),
    )
    assert unverified.available() is False
    assert not (tmp_path / "unverified" / "master.key.enc").exists()

    denied = EncryptedFileBackend(
        tmp_path / "denied",
        {"PAGEHAND_MASTER_KEY": _SECRET},
        secure=_Denied(),
    )
    assert denied.available() is False
    assert not (tmp_path / "denied" / "master.key.enc").exists()


def test_connect_fails_closed_when_database_mode_is_unproven(tmp_path: Path) -> None:
    class _Unverified:
        def facts(self) -> BackendFacts:
            return BackendFacts("posix_mode", True, "injected")

        def harden(self, path: Path, kind: FileKind) -> FileSecurity:
            return FileSecurity("posix_mode", 0o600, True, 0o600, ())

        def verify(self, path: Path) -> FileSecurity:
            return FileSecurity("posix_mode", 0o600, False, 0o644, (), "mode denied")

    with pytest.raises(PageHandError) as exc:
        sqlite_db.connect(tmp_path / "denied.db", secure=_Unverified())

    assert _error(exc) == ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert exc.value.details["reason"] == "mode denied"


class _SpyConnection:
    """Delegating wrapper that records ``close`` on the real SQLite connection."""

    def __init__(self, raw: object) -> None:
        object.__setattr__(self, "_raw", raw)
        object.__setattr__(self, "closed", False)

    def __getattr__(self, name: str) -> object:
        return getattr(object.__getattribute__(self, "_raw"), name)

    def __setattr__(self, name: str, value: object) -> None:
        setattr(object.__getattribute__(self, "_raw"), name, value)

    def close(self) -> None:
        object.__setattr__(self, "closed", True)
        object.__getattribute__(self, "_raw").close()


def test_connect_precreates_and_verifies_wal_shm_journal(tmp_path: Path) -> None:
    created: list[str] = []

    class _Recording:
        def facts(self) -> BackendFacts:
            return BackendFacts("posix_mode", True, "injected")

        def harden(self, path: Path, kind: FileKind) -> FileSecurity:
            created.append(path.name)
            if kind is FileKind.DIR:
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.touch(exist_ok=True)
            return FileSecurity("posix_mode", 0o600, True, 0o600, ())

        def verify(self, path: Path) -> FileSecurity:
            return FileSecurity("posix_mode", 0o600, True, 0o600, ())

    connection = sqlite_db.connect(tmp_path / "side.db", secure=_Recording())
    try:
        assert {"side.db-wal", "side.db-shm", "side.db-journal"} <= set(created)
    finally:
        connection.close()


def test_connect_verifies_real_sidecars_are_private(tmp_path: Path) -> None:
    backend = default_secure_file()
    connection = sqlite_db.connect(tmp_path / "real.db")
    try:
        for suffix in ("-wal", "-shm"):
            sidecar = Path(f"{tmp_path / 'real.db'}{suffix}")
            assert sidecar.exists()
            assert backend.verify(sidecar).verified is True
    finally:
        connection.close()


def test_connect_rejects_an_unverified_sidecar(tmp_path: Path) -> None:
    class _SidecarDenied:
        def facts(self) -> BackendFacts:
            return BackendFacts("posix_mode", True, "injected")

        def harden(self, path: Path, kind: FileKind) -> FileSecurity:
            if kind is FileKind.DIR:
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.touch(exist_ok=True)
            return FileSecurity("posix_mode", 0o600, True, 0o600, ())

        def verify(self, path: Path) -> FileSecurity:
            if path.name.endswith("-wal"):
                return FileSecurity("posix_mode", 0o600, False, 0o644, (), "wal denied")
            return FileSecurity("posix_mode", 0o600, True, 0o600, ())

    with pytest.raises(PageHandError) as exc:
        sqlite_db.connect(tmp_path / "side.db", secure=_SidecarDenied())
    assert _error(exc) == ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert exc.value.details["reason"] == "wal denied"


def test_connect_closes_when_a_post_connect_sidecar_denies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _SecondHardenDenied:
        def __init__(self) -> None:
            self.calls: dict[Path, int] = {}

        def facts(self) -> BackendFacts:
            return BackendFacts("posix_mode", True, "injected")

        def harden(self, path: Path, kind: FileKind) -> FileSecurity:
            count = self.calls[path] = self.calls.get(path, 0) + 1
            if path.name.endswith("-wal") and count >= 2:
                raise PageHandError(ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED, "wal denied")
            if kind is FileKind.DIR:
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.touch(exist_ok=True)
            return FileSecurity("posix_mode", 0o600, True, 0o600, ())

        def verify(self, path: Path) -> FileSecurity:
            return FileSecurity("posix_mode", 0o600, True, 0o600, ())

    real_connect = sqlite3.connect
    opened: list[_SpyConnection] = []

    def spy(*args: object, **kwargs: object) -> _SpyConnection:
        connection = _SpyConnection(real_connect(*args, **kwargs))  # type: ignore[arg-type]
        opened.append(connection)
        return connection

    monkeypatch.setattr(sqlite3, "connect", spy)
    with pytest.raises(PageHandError) as exc:
        sqlite_db.connect(tmp_path / "late.db", secure=_SecondHardenDenied())
    assert _error(exc) == ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert opened and opened[0].closed is True


def test_connect_closes_when_the_database_itself_is_unverified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _DatabaseDenied:
        def facts(self) -> BackendFacts:
            return BackendFacts("posix_mode", True, "injected")

        def harden(self, path: Path, kind: FileKind) -> FileSecurity:
            if kind is FileKind.DIR:
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.touch(exist_ok=True)
            return FileSecurity("posix_mode", 0o600, True, 0o600, ())

        def verify(self, path: Path) -> FileSecurity:
            if path.name == "db-denied.db":
                return FileSecurity("posix_mode", 0o600, False, 0o644, (), "db denied")
            return FileSecurity("posix_mode", 0o600, True, 0o600, ())

    real_connect = sqlite3.connect
    opened: list[_SpyConnection] = []

    def spy(*args: object, **kwargs: object) -> _SpyConnection:
        connection = _SpyConnection(real_connect(*args, **kwargs))  # type: ignore[arg-type]
        opened.append(connection)
        return connection

    monkeypatch.setattr(sqlite3, "connect", spy)
    with pytest.raises(PageHandError) as exc:
        sqlite_db.connect(tmp_path / "db-denied.db", secure=_DatabaseDenied())
    assert exc.value.details["reason"] == "db denied"
    assert opened and opened[0].closed is True


def test_dispatch_store_missing_conflict_and_corrupt_rows(tmp_path: Path) -> None:
    store = SqliteDispatchStore(sqlite_db.open_database(tmp_path / "d.db", now_ms=1))
    assert store.load_by_key("missing") is None
    store.save(_record())
    assert store.load_by_key("k1") is not None
    with pytest.raises(PageHandError) as conflict:
        store.save(_record(dispatch_id="d2"))
    assert _error(conflict) == ErrorCode.IDEMPOTENCY_CONFLICT

    connection = store._connection  # noqa: SLF001
    connection.execute(
        "INSERT INTO dispatch_log(dispatch_id, key, digest, session_id, state, outcome,"
        " dispatched, revision_before, revision_after, diff_json, created_ms, updated_ms)"
        " VALUES ('bad','bad','d','s','claimed',NULL,0,NULL,NULL,?,1,1)",
        ("not-json",),
    )
    connection.commit()
    with pytest.raises(PageHandError) as corrupt:
        store.load_all()
    assert _error(corrupt) == ErrorCode.INTERNAL_ERROR
    connection.execute("UPDATE dispatch_log SET diff_json='[]' WHERE dispatch_id='bad'")
    connection.commit()
    with pytest.raises(PageHandError) as shaped:
        store.load_all()
    assert _error(shaped) == ErrorCode.INTERNAL_ERROR


def test_migration_file_validation_and_apply_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(PageHandError) as none:
        migrate.migration_files(empty)
    assert _error(none) == ErrorCode.DB_SCHEMA_UNSUPPORTED

    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "bad.sql").write_text("SELECT 1", encoding="utf-8")
    with pytest.raises(PageHandError) as naming:
        migrate.migration_files(bad)
    assert _error(naming) == ErrorCode.DB_SCHEMA_UNSUPPORTED

    duplicate = tmp_path / "dup"
    duplicate.mkdir()
    (duplicate / "001_a.sql").write_text("SELECT 1", encoding="utf-8")
    (duplicate / "001_b.sql").write_text("SELECT 1", encoding="utf-8")
    with pytest.raises(PageHandError) as versions:
        migrate.migration_files(duplicate)
    assert _error(versions) == ErrorCode.DB_SCHEMA_UNSUPPORTED

    first = tmp_path / "001_base.sql"
    first.write_text(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY,"
        " name TEXT NOT NULL, applied_ms INTEGER NOT NULL, checksum TEXT NOT NULL);",
        encoding="utf-8",
    )
    second = tmp_path / "002_ok.sql"
    second.write_text("CREATE TABLE t2 (x INTEGER)", encoding="utf-8")
    connection = sqlite_db.connect(tmp_path / "skip.db")
    connection.execute(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY,"
        " name TEXT NOT NULL, applied_ms INTEGER NOT NULL, checksum TEXT NOT NULL)"
    )
    connection.execute("PRAGMA user_version=1")
    monkeypatch.setattr(migrate, "migration_files", lambda: [(1, first), (2, second)])
    assert migrate.apply(connection, now_ms=1) == 2
    connection.close()

    calls = iter([0, 99])
    monkeypatch.setattr(migrate, "migration_files", lambda: [(1, first)])
    monkeypatch.setattr(migrate, "user_version", lambda _conn: next(calls))
    newer = sqlite_db.connect(tmp_path / "newer.db")
    with pytest.raises(PageHandError) as advanced:
        migrate.apply(newer, now_ms=1)
    assert _error(advanced) == ErrorCode.DB_SCHEMA_UNSUPPORTED
    newer.close()

    broken_sql = tmp_path / "900_broken.sql"
    broken_sql.write_text("CREATE TABLE", encoding="utf-8")
    target = sqlite_db.connect(tmp_path / "broken.db")
    with pytest.raises(PageHandError) as failed:
        migrate._apply_one(target, 9, broken_sql, "sum", now_ms=1)  # noqa: SLF001
    assert _error(failed) == ErrorCode.DB_SCHEMA_UNSUPPORTED
    target.close()


def test_sqlite_profile_error_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = SqliteProfileStore(tmp_path / "p.db", now_ms=1)
    profile = store.ensure(profile_id="p_1", name="work", now_ms=1)
    monkeypatch.setattr(store, "by_name", lambda _name: None)
    monkeypatch.setattr(store, "_find", lambda _column, _value: None)
    with pytest.raises(PageHandError) as unavailable:
        store.ensure(profile_id="p_2", name="other", now_ms=2)
    assert _error(unavailable) == ErrorCode.PROFILE_CONFLICT

    monkeypatch.setattr(
        store,
        "get",
        lambda _profile_id: Profile("missing", "missing", Lifecycle.CREATED, 1, 1),
    )
    with pytest.raises(PageHandError) as absent:
        store.save_key(profile_id="missing", key_id="k", wrapped=b"w", alg="AES", now_ms=1)
    assert _error(absent) == ErrorCode.PROFILE_NOT_FOUND

    monkeypatch.setattr(store, "get", lambda _profile_id: profile)
    monkeypatch.setattr(store, "load_key", lambda _profile_id: None)
    with pytest.raises(PageHandError) as unreadable:
        store.save_key(profile_id=profile.profile_id, key_id="k", wrapped=b"w", alg="AES", now_ms=1)
    assert _error(unreadable) == ErrorCode.INTERNAL_ERROR

    class _Explodes:
        def execute(self, *_args: object, **_kwargs: object) -> object:
            raise sqlite3.Error("boom")

        def rollback(self) -> None:
            return None

    original = store._connection  # noqa: SLF001
    store._connection = _Explodes()  # type: ignore[assignment]  # noqa: SLF001
    with pytest.raises(PageHandError) as purge:
        store.purge(profile.profile_id)
    assert _error(purge) == ErrorCode.STATE_WRITE_FAILED
    with pytest.raises(PageHandError) as data:
        store.purge_data(profile.profile_id)
    assert _error(data) == ErrorCode.STATE_WRITE_FAILED
    store._connection = original  # noqa: SLF001
    store.close()


def test_sqlite_state_unreadable_after_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = SqliteProfileStore(tmp_path / "s.db", now_ms=1)
    profile = store.ensure(profile_id="p_1", name="work", now_ms=1)
    vault = SqliteStateVault(store.connection)
    vault.save(
        profile_id=profile.profile_id,
        version=1,
        nonce=b"n",
        ciphertext=b"c",
        aad="a",
        now_ms=1,
    )
    monkeypatch.setattr(vault, "load", lambda _profile_id: None)
    with pytest.raises(PageHandError) as unreadable:
        vault.save(
            profile_id=profile.profile_id,
            version=1,
            nonce=b"n",
            ciphertext=b"c",
            aad="a",
            now_ms=1,
        )
    assert _error(unreadable) == ErrorCode.STATE_WRITE_FAILED
    store.close()
