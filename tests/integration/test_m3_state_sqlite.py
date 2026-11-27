"""M3-S2 — encrypted state vault in SQLite, private modes and path jail."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

from pagehand.adapters.crypto.cipher import AesGcmCipher
from pagehand.adapters.fs.profile_home import FsProfileHome
from pagehand.adapters.sqlite.db import DIR_MODE, FILE_MODE, connect
from pagehand.adapters.sqlite.profiles import SqliteProfileStore
from pagehand.adapters.sqlite.state import SqliteStateVault
from pagehand.application.audit import AuditLog
from pagehand.application.checkpoint import CheckpointService
from pagehand.application.keys import KeyService
from pagehand.application.profiles import ProfilesService
from pagehand.application.session import SessionRegistry
from pagehand.application.state import StateService
from pagehand.config import Config
from pagehand.domain.checkpoint import CheckpointPolicy
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.state import (
    Carrier,
    CarrierState,
    Cookie,
    OriginStorage,
    StorageState,
)
from pagehand.domain.state_payload import StateBudget
from pagehand.ports.state import StateRecord
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator
from tests.fakes.keys import FakeKeyBackend


def _secret_state() -> StorageState:
    return StorageState(
        cookies=(
            Cookie(
                name="sid",
                value="super-secret-token",
                domain="app.test",
                path="/",
                expires=1_900_000_000,
                http_only=True,
                secure=True,
            ),
        ),
        origins=(OriginStorage("https://app.test", {"token": "local-secret"}),),
        idb=CarrierState(Carrier.PERSISTENT, ("app-db",), ""),
    )


def _stack(
    tmp_path: Path,
) -> tuple[StateService, SqliteProfileStore, FakeClock, SqliteStateVault, FakePage]:
    clock = FakeClock()
    store = SqliteProfileStore(tmp_path / "pagehand.db", now_ms=clock.now_ms())
    store.ensure(profile_id="p_1", name="work", now_ms=clock.now_ms())
    keys = KeyService(FakeKeyBackend(), store)
    vault = SqliteStateVault(store.connection)
    page = FakePage(
        url="https://app.test/",
        cookies_state=[
            {
                "name": "sid",
                "value": "super-secret-token",
                "domain": "app.test",
                "path": "/",
                "expires": 1_900_000_000,
                "httpOnly": True,
                "secure": True,
                "sameSite": "Lax",
            }
        ],
        local_storage={"https://app.test": {"token": "local-secret"}},
        session_storage={"draft": "tab-only"},
        idb_names=["app-db"],
    )
    from pagehand.adapters.playwright.state import PlaywrightStateCapture

    service = StateService(
        PlaywrightStateCapture(), vault, AesGcmCipher(), keys, clock, budget=StateBudget()
    )
    return service, store, clock, vault, page


async def _session(clock: FakeClock, page: FakePage) -> object:
    registry = SessionRegistry(FakeBrowserDriver(page), clock, SeqIdGenerator())
    return await registry.open(profile_id="p_1", context_mode="persistent")


async def test_t330_state_rows_are_ciphertext_only(tmp_path: Path) -> None:
    service, store, clock, vault, page = _stack(tmp_path)
    session = await _session(clock, page)
    checkpoint = await service.checkpoint(
        session,  # type: ignore[arg-type]
        seq=1,
        at_ms=clock.now_ms(),
        last_url="https://app.test/",
        tabs=("https://app.test/",),
        consistent=True,
        now_ms=clock.now_ms(),
    )
    assert checkpoint.bytes > 0
    row = store.connection.execute("SELECT * FROM profile_state WHERE profile_id='p_1'").fetchone()
    assert bytes(row["nonce"])
    assert b"super-secret-token" not in bytes(row["ciphertext"])
    assert b"local-secret" not in bytes(row["ciphertext"])
    assert b"tab-only" not in bytes(row["ciphertext"])
    assert str(row["aad"]) == "pagehand:state:v1:p_1"
    loaded = service.load_checkpoint("p_1", now_ms=clock.now_ms())
    assert loaded is not None
    assert loaded.state.cookies[0].value == "super-secret-token"
    assert loaded.state.origins[0].local["token"] == "local-secret"
    assert loaded.state.origins[0].session == {}
    assert loaded.state.idb.carrier is Carrier.PERSISTENT
    assert loaded.checkpoint.seq == 1
    assert vault.load("p_1") is not None
    store.close()


async def test_t331_tamper_version_and_aad_are_named(tmp_path: Path) -> None:
    service, store, clock, _vault, page = _stack(tmp_path)
    session = await _session(clock, page)
    await service.checkpoint(
        session,  # type: ignore[arg-type]
        seq=1,
        at_ms=clock.now_ms(),
        last_url="https://app.test/",
        tabs=(),
        consistent=True,
        now_ms=clock.now_ms(),
    )
    store.connection.execute(
        "UPDATE profile_state SET ciphertext=? WHERE profile_id='p_1'", (b"tampered",)
    )
    store.connection.commit()
    with pytest.raises(PageHandError) as tamper:
        service.load_checkpoint("p_1", now_ms=clock.now_ms())
    assert tamper.value.code is ErrorCode.STATE_CORRUPT
    store.connection.execute("UPDATE profile_state SET version=99 WHERE profile_id='p_1'")
    store.connection.commit()
    with pytest.raises(PageHandError) as version:
        service.load_checkpoint("p_1", now_ms=clock.now_ms())
    assert version.value.code is ErrorCode.STATE_VERSION_UNSUPPORTED
    store.connection.execute(
        "UPDATE profile_state SET version=1, aad='wrong' WHERE profile_id='p_1'"
    )
    store.connection.commit()
    with pytest.raises(PageHandError) as aad:
        service.load_checkpoint("p_1", now_ms=clock.now_ms())
    assert aad.value.code is ErrorCode.STATE_CORRUPT
    store.close()


def test_t332_vault_enforces_profile_fk_and_delete(tmp_path: Path) -> None:
    clock = FakeClock()
    store = SqliteProfileStore(tmp_path / "pagehand.db", now_ms=clock.now_ms())
    vault = SqliteStateVault(store.connection)
    with pytest.raises(PageHandError) as exc:
        vault.save(
            profile_id="missing",
            version=1,
            nonce=b"0" * 12,
            ciphertext=b"ct",
            aad="aad",
            now_ms=1,
        )
    assert exc.value.code is ErrorCode.PROFILE_NOT_FOUND
    store.ensure(profile_id="p_1", name="work", now_ms=1)
    vault.save(profile_id="p_1", version=1, nonce=b"0" * 12, ciphertext=b"ct", aad="aad", now_ms=1)
    assert vault.load("p_1") is not None
    vault.delete("p_1")
    assert vault.load("p_1") is None
    vault.close()
    store.close()


def test_t333_write_failure_is_state_write_failed(tmp_path: Path) -> None:
    clock = FakeClock()
    store = SqliteProfileStore(tmp_path / "pagehand.db", now_ms=clock.now_ms())
    store.ensure(profile_id="p_1", name="work", now_ms=1)
    connection = connect(tmp_path / "pagehand.db")
    vault = SqliteStateVault(connection)
    connection.close()
    with pytest.raises(PageHandError) as exc:
        vault.save(
            profile_id="p_1",
            version=1,
            nonce=b"0" * 12,
            ciphertext=b"ct",
            aad="aad",
            now_ms=1,
        )
    assert exc.value.code is ErrorCode.STATE_WRITE_FAILED
    store.close()


def test_t334_rollback_failure_does_not_mask_the_named_error(tmp_path: Path) -> None:
    clock = FakeClock()
    store = SqliteProfileStore(tmp_path / "pagehand.db", now_ms=clock.now_ms())
    vault = SqliteStateVault(store.connection)
    store.connection.close()
    with pytest.raises(PageHandError) as exc:
        vault.save(
            profile_id="p_1",
            version=1,
            nonce=b"0" * 12,
            ciphertext=b"ct",
            aad="aad",
            now_ms=1,
        )
    assert exc.value.code is ErrorCode.STATE_WRITE_FAILED


def test_t335_state_file_and_directory_modes_are_private(tmp_path: Path) -> None:
    store = SqliteProfileStore(tmp_path / "private" / "pagehand.db", now_ms=1)
    store.close()
    assert FILE_MODE == 0o600
    assert DIR_MODE == 0o700
    if os.name != "nt":
        assert (tmp_path / "private").stat().st_mode & 0o777 == DIR_MODE
        assert (tmp_path / "private" / "pagehand.db").stat().st_mode & 0o777 == FILE_MODE


def test_t336_persistent_home_is_jailed_and_private(tmp_path: Path) -> None:
    home = FsProfileHome(tmp_path / "profiles")
    created = Path(home.ensure("p_1"))
    assert created.is_dir()
    assert home.exists("p_1") is True
    if os.name != "nt":
        assert created.stat().st_mode & 0o777 == DIR_MODE
    with pytest.raises(PageHandError) as escape:
        home.ensure("../escape")
    assert escape.value.code is ErrorCode.TOOL_ACTION_INVALID
    with pytest.raises(PageHandError) as slash:
        home.ensure("a/b")
    assert slash.value.code is ErrorCode.TOOL_ACTION_INVALID
    (created / "data.bin").write_bytes(b"x")
    home.remove("p_1")
    assert home.exists("p_1") is False
    home.remove("p_1")


async def test_t337_persistent_context_conflict_is_config_invalid(tmp_path: Path) -> None:
    clock = FakeClock()
    store = SqliteProfileStore(tmp_path / "pagehand.db", now_ms=clock.now_ms())
    registry = SessionRegistry(
        FakeBrowserDriver(FakePage(url="https://app.test/")), clock, SeqIdGenerator()
    )
    home = FsProfileHome(tmp_path / "profiles")
    audit = AuditLog()
    persistent = ProfilesService(
        store,
        registry,
        clock,
        SeqIdGenerator(),
        audit=audit,
        home=home,
        context_mode="persistent",
    )
    profile = persistent.ensure("work")
    session = await persistent.open(profile_id=profile.profile_id)
    assert home.exists(profile.profile_id) is True
    assert session.context_mode == "persistent"
    await registry.close(session.session_id)
    ephemeral = ProfilesService(
        store,
        registry,
        clock,
        SeqIdGenerator(),
        audit=audit,
        home=home,
        context_mode="ephemeral",
    )
    with pytest.raises(PageHandError) as exc:
        await ephemeral.open(profile_id=profile.profile_id)
    assert exc.value.code is ErrorCode.CONFIG_INVALID
    assert exc.value.details["existing_mode"] == "persistent"
    await persistent.delete(profile.profile_id)
    assert home.exists(profile.profile_id) is False
    store.close()


async def test_t338_checkpoint_service_uses_the_sqlite_vault(tmp_path: Path) -> None:
    service, store, clock, _vault, page = _stack(tmp_path)
    registry = SessionRegistry(FakeBrowserDriver(page), clock, SeqIdGenerator())
    session = await registry.open(profile_id="p_1", context_mode="persistent")
    checkpoints = CheckpointService(service, clock, policy=CheckpointPolicy())
    saved = await checkpoints.force(session, now_ms=clock.now_ms())
    assert saved.seq == 1
    clock.advance(1_000)
    recovery = checkpoints.recover("p_1", now_ms=clock.now_ms())
    assert recovery is not None
    assert recovery.checkpoint.seq == 1
    assert recovery.lag_ms == 1_000
    assert recovery.state.cookies[0].name == "sid"
    record = store.connection.execute(
        "SELECT ciphertext FROM profile_state WHERE profile_id='p_1'"
    ).fetchone()
    assert b"sid" not in bytes(record["ciphertext"])
    store.close()


def test_t339_state_record_shape_matches_the_ciphertext_columns(tmp_path: Path) -> None:
    clock = FakeClock()
    store = SqliteProfileStore(tmp_path / "pagehand.db", now_ms=clock.now_ms())
    store.ensure(profile_id="p_1", name="work", now_ms=1)
    vault = SqliteStateVault(store.connection)
    record = vault.save(
        profile_id="p_1",
        version=1,
        nonce=b"n" * 12,
        ciphertext=b"c",
        aad="pagehand:state:v1:p_1",
        now_ms=5,
    )
    assert isinstance(record, StateRecord)
    assert record.updated_ms == 5
    assert vault.load("p_1") == record
    store.close()


def test_t340_sqlite_config_defaults_keep_state_disabled_without_keys(tmp_path: Path) -> None:
    config = Config(db_path=tmp_path / "pagehand.db", durable_profiles=True)
    assert config.context_mode == "ephemeral"
    assert config.state_budget_bytes > 0
    assert config.checkpoint_every_actions == 10
    assert config.max_lifetime_ms == 0


def test_t341_state_db_is_not_world_readable(tmp_path: Path) -> None:
    path = tmp_path / "pagehand.db"
    connection = connect(path)
    try:
        connection.execute("CREATE TABLE IF NOT EXISTS probe(x INTEGER)")
    finally:
        connection.close()
    assert sqlite3.sqlite_version_info >= (3, 35)
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == FILE_MODE
