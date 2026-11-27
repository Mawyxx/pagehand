"""M3-S3 unit — encrypted export/import bundles, KDF, tamper and no partial write."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from pagehand.composition import App, build_app
from pagehand.config import Config, Toolset
from pagehand.domain.bundle import BUNDLE_VERSION, parse_manifest
from pagehand.domain.checkpoint import Checkpoint
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.state import Carrier, CarrierState, Cookie, OriginStorage, StorageState
from pagehand.interfaces.mcp.contract import ToolResult
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.secrets import FakePassphrase, FakeSecretSource
from tests.fakes.storage import FakeStorageOps

SECRET_COOKIE = "cookie-secret-value"
SECRET_LOCAL = "local-secret-value"


def _config(tmp_path: Path) -> Config:
    return Config(
        toolset=Toolset.STATE,
        real_io=False,
        durable_profiles=True,
        db_path=tmp_path / "pagehand.db",
        persistent_root=tmp_path / "profiles",
        state_bundle_root=tmp_path / "bundles",
        secret_root=tmp_path / "secrets",
    )


async def _app(tmp_path: Path) -> App:
    clock = FakeClock()
    app = await build_app(
        _config(tmp_path),
        driver=FakeBrowserDriver(FakePage(url="https://app.test/")),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
        passphrase=FakePassphrase({"EXPORT": "export-passphrase", "WRONG": "wrong-passphrase-xx"}),
        secret_source=FakeSecretSource(),
    )
    return app


def _state() -> StorageState:
    return StorageState(
        cookies=(
            Cookie(
                name="sid",
                value=SECRET_COOKIE,
                domain="app.test",
                path="/",
                expires=1_900_000_000,
                http_only=True,
                secure=True,
            ),
        ),
        origins=(OriginStorage("https://app.test", {"token": SECRET_LOCAL}),),
        idb=CarrierState(Carrier.UNSUPPORTED, (), "storage_state does not carry IndexedDB"),
        caches=CarrierState(Carrier.UNSUPPORTED, (), "storage_state does not carry caches"),
    )


def _seed(app: App, profile_id: str, state: StorageState | None = None) -> None:
    assert app.state is not None
    app.state.persist(
        profile_id,
        state or _state(),
        Checkpoint(
            seq=1,
            at_ms=app.clock.now_ms(),
            last_url="https://app.test/",
            tabs=("https://app.test/",),
        ),
        now_ms=app.clock.now_ms(),
    )


def _error(result: ToolResult) -> str:
    assert result.ok is False
    error = result.error
    assert error is not None
    return str(error["code"])


async def _ensure(app: App, name: str) -> str:
    result = await app.tools.dispatch("page_profile", {"action": "ensure", "name": name})
    assert result.ok is True, result.error
    return str(result.data["profile"]["profile_id"])


async def _export(
    app: App, profile_id: str, *, include: list[str] | None = None
) -> dict[str, object]:
    result = await app.tools.dispatch(
        "page_profile",
        {
            "action": "export",
            "profile_id": profile_id,
            "include": include,
            "passphrase_ref": "EXPORT",
        },
    )
    assert result.ok is True, result.error
    return result.data


async def test_profile_bundle_round_trip_without_master_or_plaintext(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        source_id = await _ensure(app, "source")
        _seed(app, source_id)
        exported = await _export(app, source_id)
        path = Path(str(exported["bundle"]))
        assert path.exists()
        blob = path.read_bytes()
        assert SECRET_COOKIE.encode() not in blob
        assert SECRET_LOCAL.encode() not in blob
        assert bytes(range(32)) not in blob
        if os.name != "nt":
            assert path.stat().st_mode & 0o777 == 0o600
        manifest = parse_manifest(_raw_manifest(blob))
        assert manifest.counts["cookies"] == 1
        assert manifest.counts["local_storage"] == 1
        assert "value" not in json.dumps(manifest.payload())

        imported = await app.tools.dispatch(
            "page_profile",
            {"action": "import", "bundle": path.name, "name": "copy", "passphrase_ref": "EXPORT"},
        )
        assert imported.ok is True, imported.error
        copy_id = imported.data["profile"]["profile_id"]
        assert copy_id != source_id
        assert app.state is not None
        loaded = app.state.load_checkpoint(copy_id, now_ms=app.clock.now_ms())
        assert loaded is not None
        assert loaded.state.cookies[0].value == SECRET_COOKIE
        assert loaded.state.origins[0].local["token"] == SECRET_LOCAL
        assert loaded.state.idb.carrier is Carrier.UNSUPPORTED
    finally:
        await app.close()


def _raw_manifest(blob: bytes) -> bytes:
    offset = 5 + 16
    declared = int.from_bytes(blob[offset : offset + 4], "big")
    return blob[offset + 4 : offset + 4 + declared]


async def test_manifest_is_value_free_and_readable_without_passphrase(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        source_id = await _ensure(app, "source")
        _seed(app, source_id)
        exported = await _export(app, source_id)
        manifest = await _manifest(app, Path(str(exported["bundle"])).name)
        text = json.dumps(manifest)
        assert SECRET_COOKIE not in text and SECRET_LOCAL not in text
        assert set(manifest["counts"]) == {"cookies", "local_storage", "indexed_db", "caches"}
    finally:
        await app.close()


async def _manifest(app: App, ref: str) -> dict[str, object]:
    return app.bundles.read_manifest(ref)


async def test_bundle_errors_are_named_and_no_partial_write(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        source_id = await _ensure(app, "source")
        _seed(app, source_id)
        exported = await _export(app, source_id)
        path = Path(str(exported["bundle"]))
        target_id = await _ensure(app, "target")
        _seed(
            app,
            target_id,
            StorageState(
                cookies=(Cookie(name="keep", value="keep-me", domain="app.test"),),
                origins=(OriginStorage("https://app.test", {"keep": "yes"}),),
            ),
        )
        wrong = await app.tools.dispatch(
            "page_profile",
            {
                "action": "import",
                "bundle": path.name,
                "name": "target",
                "mode": "replace",
                "passphrase_ref": "WRONG",
            },
        )
        assert _error(wrong) == ErrorCode.KEY_MISMATCH
        assert app.state is not None
        untouched = app.state.load_checkpoint(target_id, now_ms=app.clock.now_ms())
        assert untouched is not None
        assert untouched.state.cookies[0].value == "keep-me"

        blob = path.read_bytes()
        path.write_bytes(b"XXXX" + blob[4:])
        corrupt = await app.tools.dispatch(
            "page_profile", {"action": "import", "bundle": path.name, "passphrase_ref": "EXPORT"}
        )
        assert _error(corrupt) == ErrorCode.STATE_CORRUPT

        path.write_bytes(blob[:4] + bytes([BUNDLE_VERSION + 1]) + blob[5:])
        version = await app.tools.dispatch(
            "page_profile", {"action": "import", "bundle": path.name, "passphrase_ref": "EXPORT"}
        )
        assert _error(version) == ErrorCode.STATE_VERSION_UNSUPPORTED

        tampered = bytearray(blob)
        encoded = _raw_manifest(blob)
        index = blob.index(encoded)
        tampered[index + 5] = ord("9")
        path.write_bytes(bytes(tampered))
        manifest_tamper = await app.tools.dispatch(
            "page_profile", {"action": "import", "bundle": path.name, "passphrase_ref": "EXPORT"}
        )
        assert _error(manifest_tamper) in {
            ErrorCode.KEY_MISMATCH,
            ErrorCode.STATE_CORRUPT,
        }
    finally:
        await app.close()


async def test_merge_keeps_target_keys_and_replace_drops_them(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        source_id = await _ensure(app, "source")
        _seed(app, source_id)
        exported = await _export(app, source_id)
        ref = Path(str(exported["bundle"])).name
        merge_id = await _ensure(app, "merge")
        _seed(
            app,
            merge_id,
            StorageState(
                cookies=(Cookie(name="keep", value="keep-me", domain="app.test"),),
                origins=(OriginStorage("https://app.test", {"keep": "yes"}),),
            ),
        )
        merged = await app.tools.dispatch(
            "page_profile",
            {
                "action": "import",
                "bundle": ref,
                "name": "merge",
                "mode": "merge",
                "passphrase_ref": "EXPORT",
            },
        )
        assert merged.ok is True, merged.error
        assert app.state is not None
        state = app.state.load_checkpoint(merge_id, now_ms=app.clock.now_ms())
        assert state is not None
        names = {cookie.name for cookie in state.state.cookies}
        assert names == {"sid", "keep"}

        replace_id = await _ensure(app, "replace")
        _seed(
            app,
            replace_id,
            StorageState(
                cookies=(Cookie(name="keep", value="keep-me", domain="app.test"),),
                origins=(OriginStorage("https://app.test", {"keep": "yes"}),),
            ),
        )
        replaced = await app.tools.dispatch(
            "page_profile",
            {
                "action": "import",
                "bundle": ref,
                "name": "replace",
                "mode": "replace",
                "passphrase_ref": "EXPORT",
            },
        )
        assert replaced.ok is True, replaced.error
        state = app.state.load_checkpoint(replace_id, now_ms=app.clock.now_ms())
        assert state is not None
        assert {cookie.name for cookie in state.state.cookies} == {"sid"}
        assert state.state.origins[0].local == {"token": SECRET_LOCAL}
    finally:
        await app.close()


async def test_explicit_idb_export_on_ephemeral_is_named(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        source_id = await _ensure(app, "source")
        _seed(app, source_id)
        result = await app.tools.dispatch(
            "page_profile",
            {
                "action": "export",
                "profile_id": source_id,
                "include": ["indexed_db"],
                "passphrase_ref": "EXPORT",
            },
        )
        assert _error(result) == ErrorCode.IDB_EXPORT_UNSUPPORTED
    finally:
        await app.close()


async def test_bundle_path_escape_is_policy_blocked(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        source_id = await _ensure(app, "source")
        _seed(app, source_id)
        result = await app.tools.dispatch(
            "page_profile",
            {
                "action": "export",
                "profile_id": source_id,
                "path": "../escape.bin",
                "passphrase_ref": "EXPORT",
            },
        )
        assert _error(result) == ErrorCode.POLICY_BLOCKED
        assert app.bundles._store is not None  # noqa: SLF001 - store owner exists
    finally:
        await app.close()


async def test_import_mode_and_cleanup_on_failure(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        source_id = await _ensure(app, "source")
        _seed(app, source_id)
        exported = await _export(app, source_id)
        ref = Path(str(exported["bundle"])).name
        bad_mode = await app.tools.dispatch(
            "page_profile", {"action": "import", "bundle": ref, "mode": "sideways"}
        )
        assert _error(bad_mode) == ErrorCode.TOOL_ACTION_INVALID
        original = app.bundles._persist  # noqa: SLF001

        def explode(*_args: object, **_kwargs: object) -> object:
            raise PageHandError(ErrorCode.STATE_WRITE_FAILED, "boom")

        app.bundles._persist = explode  # type: ignore[method-assign]  # noqa: SLF001
        try:
            failed = await app.tools.dispatch(
                "page_profile",
                {"action": "import", "bundle": ref, "name": "cleanup", "passphrase_ref": "EXPORT"},
            )
            assert _error(failed) == ErrorCode.STATE_WRITE_FAILED
        finally:
            app.bundles._persist = original  # type: ignore[method-assign]  # noqa: SLF001
        gone = await app.tools.dispatch(
            "page_profile", {"action": "get", "profile_name": "cleanup"}
        )
        assert _error(gone) == ErrorCode.PROFILE_NOT_FOUND
    finally:
        await app.close()


async def test_export_include_subset_and_checkpoint_payload_variants(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    try:
        source_id = await _ensure(app, "source")
        _seed(app, source_id)
        subset = await _export(app, source_id, include=["cookies"])
        assert subset["manifest"]["include"] == ["cookies"]
        assert subset["manifest"]["counts"]["local_storage"] == 0
        assert app.state is not None
        profile = app.profiles.get(source_id)
        assert app.bundles._state is not None  # noqa: SLF001
        checkpoint = app.bundles._persist(  # noqa: SLF001
            profile,
            StorageState(),
            None,
            {"checkpoint": {"last_url": "https://x.test/", "tabs": ["a", "b"]}},
        )
        assert checkpoint.seq == 1
        loaded = app.state.load_checkpoint(source_id, now_ms=app.clock.now_ms())
        assert loaded is not None and loaded.checkpoint.last_url == "https://x.test/"
        app.bundles._persist(profile, StorageState(), None, {"checkpoint": "bad"})  # noqa: SLF001
        with pytest.raises(PageHandError) as exc:
            app.bundles._persist(  # noqa: SLF001
                profile, StorageState(), None, {"checkpoint": {"last_url": 5, "tabs": "x"}}
            )
        assert exc.value.code is ErrorCode.STATE_CORRUPT
        with pytest.raises(PageHandError) as exc:
            app.bundles._persist(  # noqa: SLF001
                profile, StorageState(), None, {"checkpoint": {"tabs": [1]}}
            )
        assert exc.value.code is ErrorCode.STATE_CORRUPT
        saved = app.bundles._state  # noqa: SLF001
        app.bundles._state = None  # noqa: SLF001
        missing = await app.tools.dispatch(
            "page_profile", {"action": "export", "profile_id": source_id}
        )
        assert _error(missing) == ErrorCode.CONFIG_INVALID
        app.bundles._state = saved  # noqa: SLF001
    finally:
        await app.close()
