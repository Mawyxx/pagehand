"""M3-S1 — SQLite foundation, migration path and durable profile delivery."""

from __future__ import annotations

import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from scripts import prime_check as pc

from pagehand.adapters.sqlite.db import DIR_MODE, FILE_MODE, connect
from pagehand.adapters.sqlite.migrate import apply, latest_version
from pagehand.adapters.sqlite.profiles import SqliteProfileStore
from pagehand.composition import build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.profile import Lifecycle
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock


def _db(tmp_path: Path) -> Path:
    return tmp_path / "pagehand.db"


def _store(path: Path) -> SqliteProfileStore:
    return SqliteProfileStore(path, now_ms=1)


def test_t312_pragmas_are_durable(tmp_path: Path) -> None:
    connection = connect(_db(tmp_path))
    try:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert int(connection.execute("PRAGMA synchronous").fetchone()[0]) == 2
        assert int(connection.execute("PRAGMA foreign_keys").fetchone()[0]) == 1
        assert int(connection.execute("PRAGMA busy_timeout").fetchone()[0]) > 0
    finally:
        connection.close()
    memory = connect(Path(":memory:"))
    try:
        assert memory.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        memory.close()


def test_t313_migration_creates_five_tables(tmp_path: Path) -> None:
    connection = connect(_db(tmp_path))
    try:
        assert apply(connection, now_ms=1) == latest_version()
        tables = {
            str(row["name"])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
    finally:
        connection.close()
    assert {
        "schema_migrations",
        "profiles",
        "profile_keys",
        "profile_state",
        "session_manifests",
    } <= tables
    # M3-S4 adds the durable dispatch log as an additive migration (ADR 0050).
    assert "dispatch_log" in tables


def test_t314_db_modes_are_private(tmp_path: Path) -> None:
    path = _db(tmp_path)
    connection = connect(path)
    connection.close()
    assert FILE_MODE == 0o600
    assert DIR_MODE == 0o700
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == FILE_MODE
        assert path.parent.stat().st_mode & 0o777 == DIR_MODE


def test_t315_migrate_is_idempotent(tmp_path: Path) -> None:
    connection = connect(_db(tmp_path))
    try:
        apply(connection, now_ms=1)
        assert apply(connection, now_ms=2) == latest_version()
        rows = connection.execute("SELECT COUNT(*) AS n FROM schema_migrations").fetchone()
        # One row per applied version; S4 added 002_dispatch + 003_auth_epoch.
        assert int(rows["n"]) == latest_version()
        versions = connection.execute(
            "SELECT COUNT(DISTINCT version) AS n FROM schema_migrations"
        ).fetchone()
        assert int(versions["n"]) == latest_version()
    finally:
        connection.close()


def test_t316_newer_user_version_is_unsupported(tmp_path: Path) -> None:
    connection = connect(_db(tmp_path))
    try:
        connection.execute("PRAGMA user_version=99")
        with pytest.raises(PageHandError) as exc:
            apply(connection, now_ms=1)
        assert exc.value.code is ErrorCode.DB_SCHEMA_UNSUPPORTED
    finally:
        connection.close()
    from pagehand.adapters.sqlite.db import open_database

    with pytest.raises(PageHandError) as opened:
        open_database(_db(tmp_path), now_ms=1)
    assert opened.value.code is ErrorCode.DB_SCHEMA_UNSUPPORTED


def test_t317_orphan_profile_key_is_rejected(tmp_path: Path) -> None:
    store = _store(_db(tmp_path))
    try:
        with pytest.raises(PageHandError) as exc:
            store.save_key(
                profile_id="missing",
                key_id="k1",
                wrapped=b"x",
                alg="AES-256-GCM",
                now_ms=1,
            )
        assert exc.value.code is ErrorCode.PROFILE_NOT_FOUND
        with pytest.raises(sqlite3.IntegrityError):
            store.connection.execute(
                "INSERT INTO profile_keys"
                "(profile_id, key_id, wrapped_dek, alg, created_ms, rotated_ms)"
                " VALUES ('missing','k1',x'00','AES-256-GCM',1,1)"
            )
    finally:
        store.close()


def test_t318_concurrent_ensure_has_one_winner(tmp_path: Path) -> None:
    import threading

    path = _db(tmp_path)
    first_store = SqliteProfileStore(path, now_ms=1)
    second_store = SqliteProfileStore(path, now_ms=1)
    barrier = threading.Barrier(2)

    def ensure_with(store: SqliteProfileStore, profile_id: str) -> str:
        barrier.wait()
        return store.ensure(profile_id=profile_id, name="race", now_ms=1).profile_id

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(ensure_with, first_store, "p_a"),
                pool.submit(ensure_with, second_store, "p_b"),
            ]
            ids = [future.result() for future in futures]
        rows = first_store.connection.execute(
            "SELECT COUNT(*) AS n FROM profiles WHERE name='race'"
        ).fetchone()
        assert int(rows["n"]) == 1
        assert len(set(ids)) == 1
        assert first_store.by_name("race") is not None
    finally:
        first_store.close()
        second_store.close()


def test_t319_no_ddl_in_app() -> None:
    assert pc.check_no_ddl().status == "PASS"
    assert pc.check_migration_path().status == "PASS"


def test_t329_ensure_creates_created_lifecycle(tmp_path: Path) -> None:
    store = _store(_db(tmp_path))
    try:
        profile = store.ensure(profile_id="p_1", name="work", now_ms=7)
        assert profile.lifecycle is Lifecycle.CREATED
        assert profile.created_ms == 7
    finally:
        store.close()


def test_t330_sqlite_ensure_is_idempotent(tmp_path: Path) -> None:
    store = _store(_db(tmp_path))
    try:
        first = store.ensure(profile_id="p_1", name="work", now_ms=1)
        second = store.ensure(profile_id="p_2", name="work", now_ms=2)
        assert first.profile_id == second.profile_id == "p_1"
        rows = store.connection.execute(
            "SELECT COUNT(*) AS n FROM profiles WHERE name='work'"
        ).fetchone()
        assert int(rows["n"]) == 1
        with pytest.raises(PageHandError) as conflict:
            store.ensure(profile_id="p_1", name="other", now_ms=3)
        assert conflict.value.code is ErrorCode.PROFILE_CONFLICT
    finally:
        store.close()


def test_t332_list_hides_deleted_keeps_archived(tmp_path: Path) -> None:
    store = _store(_db(tmp_path))
    try:
        live = store.ensure(profile_id="p_1", name="live", now_ms=1)
        archived = store.ensure(profile_id="p_2", name="old", now_ms=1)
        deleted = store.ensure(profile_id="p_3", name="gone", now_ms=1)
        store.save(archived.archive(2))
        store.save(deleted.delete(3))
        listed = {profile.name for profile in store.list()}
        assert listed == {"live", "old"}
        assert live.profile_id == "p_1"
    finally:
        store.close()


def test_t333_unknown_profile_is_named(tmp_path: Path) -> None:
    store = _store(_db(tmp_path))
    try:
        with pytest.raises(PageHandError) as exc:
            store.get("missing")
        assert exc.value.code is ErrorCode.PROFILE_NOT_FOUND
        missing = store.ensure(profile_id="p_1", name="work", now_ms=1)
        unknown = missing.__class__(
            profile_id="absent",
            name="absent",
            lifecycle=missing.lifecycle,
            created_ms=1,
            updated_ms=1,
        )
        with pytest.raises(PageHandError) as save:
            store.save(unknown)
        assert save.value.code is ErrorCode.PROFILE_NOT_FOUND
        with pytest.raises(PageHandError) as lookup:
            store._find("unsupported", "x")  # noqa: SLF001 - adapter invariant
        assert lookup.value.code is ErrorCode.INTERNAL_ERROR
    finally:
        store.close()


def test_t337_profile_state_is_ciphertext_only(tmp_path: Path) -> None:
    store = _store(_db(tmp_path))
    try:
        columns = {
            str(row["name"])
            for row in store.connection.execute("PRAGMA table_info(profile_state)").fetchall()
        }
    finally:
        store.close()
    assert columns == {"profile_id", "version", "nonce", "ciphertext", "aad", "updated_ms"}
    assert not {"state_json", "payload", "plaintext"} & columns


def test_t338_session_manifest_is_profile_owned(tmp_path: Path) -> None:
    store = _store(_db(tmp_path))
    try:
        profile = store.ensure(profile_id="p_1", name="work", now_ms=1)
        store.insert_manifest(
            session_id="s_1", profile_id=profile.profile_id, manifest=b"ciphertext", now_ms=2
        )
        row = store.connection.execute(
            "SELECT manifest FROM session_manifests WHERE session_id='s_1'"
        ).fetchone()
        assert bytes(row["manifest"]) == b"ciphertext"
        first = store.save_key(
            profile_id=profile.profile_id,
            key_id="k1",
            wrapped=b"wrapped-1",
            alg="AES-256-GCM",
            now_ms=3,
        )
        again = store.save_key(
            profile_id=profile.profile_id,
            key_id="k2",
            wrapped=b"wrapped-2",
            alg="AES-256-GCM",
            now_ms=4,
        )
        assert first.key_id == "k1"
        assert again.key_id == "k2"
        assert again.created_ms == first.created_ms
        assert store.load_key(profile.profile_id) is not None
        assert store.load_key("absent") is None
        with pytest.raises(PageHandError) as exc:
            store.insert_manifest(session_id="s_2", profile_id="missing", manifest=b"x", now_ms=5)
        assert exc.value.code is ErrorCode.PROFILE_NOT_FOUND
    finally:
        store.close()


async def test_t404_profile_survives_24h_rebuild(tmp_path: Path) -> None:
    clock = FakeClock()
    config = Config(real_io=False, durable_profiles=True, db_path=_db(tmp_path))
    first = await build_app(config, driver=FakeBrowserDriver(FakePage()), clock=clock)
    try:
        opened = await first.tools.dispatch(
            "page_session", {"action": "open", "profile_name": "alpha"}
        )
        assert opened.ok is True
        assert opened.data is not None
    finally:
        await first.close()
    clock.advance(24 * 60 * 60 * 1_000)
    second = await build_app(config, driver=FakeBrowserDriver(FakePage()), clock=clock)
    try:
        listed = {item["name"]: item for item in second.profiles.list()}
        assert "alpha" in listed
        assert listed["alpha"]["status"] == "created"
        assert listed["alpha"]["live_session_id"] is None
    finally:
        await second.close()


async def test_t603_restart_derives_status_from_lifecycle(tmp_path: Path) -> None:
    clock = FakeClock()
    config = Config(real_io=False, durable_profiles=True, db_path=_db(tmp_path))
    first = await build_app(config, driver=FakeBrowserDriver(FakePage()), clock=clock)
    try:
        profile = first.profiles.ensure("work")
        session = await first.profiles.open(profile_id=profile.profile_id)
        await first.sessions.close(session.session_id)
        await first.profiles.archive(profile.profile_id)
    finally:
        await first.close()
    second = await build_app(config, driver=FakeBrowserDriver(FakePage()), clock=clock)
    try:
        listed = {item["name"]: item for item in second.profiles.list()}
        assert listed["work"]["status"] == "suspended"
        assert listed["work"]["lifecycle"] == "archived"
        assert listed["work"]["live_session_id"] is None
    finally:
        await second.close()


def test_t607_migration_checksum_drift_fails_closed(tmp_path: Path) -> None:
    connection = connect(_db(tmp_path))
    try:
        apply(connection, now_ms=1)
        connection.execute("UPDATE schema_migrations SET checksum='tampered' WHERE version=1")
        connection.commit()
        with pytest.raises(PageHandError) as exc:
            apply(connection, now_ms=2)
        assert exc.value.code is ErrorCode.DB_SCHEMA_UNSUPPORTED
    finally:
        connection.close()
