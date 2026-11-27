"""Unit — bundle format, filesystem jail and carrier/subset edge paths."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from pagehand.adapters.fs.bundles import FsBundleStore
from pagehand.domain.bundle import (
    BUNDLE_MAGIC,
    BUNDLE_VERSION,
    BundleManifest,
    compose_bundle,
    manifest_aad,
    manifest_bytes,
    merge_bundle,
    parse_manifest,
    payload_counts,
    split_bundle,
    state_subset,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secure_file import FileKind
from pagehand.domain.state import (
    Carrier,
    CarrierState,
    Cookie,
    OriginStorage,
    StorageState,
)
from pagehand.ports.secure_file import BackendFacts, FileSecurity


def _error(exc: pytest.ExceptionInfo[PageHandError]) -> ErrorCode:
    return exc.value.code


def _manifest(**overrides: object) -> BundleManifest:
    payload: dict[str, object] = {
        "kind": "state",
        "profile_id": "p_1",
        "name": "work",
        "created_ms": 1,
        "counts": {"cookies": 1, "local_storage": 0, "indexed_db": 0, "caches": 0},
    }
    payload.update(overrides)
    return BundleManifest(**payload)  # type: ignore[arg-type]


def test_manifest_round_trip_and_invalid_fields() -> None:
    manifest = _manifest()
    assert parse_manifest(manifest_bytes(manifest)).profile_id == "p_1"
    with pytest.raises(PageHandError) as exc:
        parse_manifest(b"not json")
    assert _error(exc) == ErrorCode.STATE_CORRUPT
    bad = manifest.payload() | {"format": "other"}
    with pytest.raises(PageHandError) as exc:
        parse_manifest(json.dumps(bad).encode())
    assert _error(exc) == ErrorCode.STATE_CORRUPT
    bad = manifest.payload() | {"version": 99}
    with pytest.raises(PageHandError) as exc:
        parse_manifest(json.dumps(bad).encode())
    assert _error(exc) == ErrorCode.STATE_VERSION_UNSUPPORTED
    bad = manifest.payload() | {"kind": "other"}
    with pytest.raises(PageHandError) as exc:
        parse_manifest(json.dumps(bad).encode())
    assert _error(exc) == ErrorCode.STATE_CORRUPT
    bad = manifest.payload() | {"counts": {"cookies": -1}}
    with pytest.raises(PageHandError) as exc:
        parse_manifest(json.dumps(bad).encode())
    assert _error(exc) == ErrorCode.STATE_CORRUPT
    bad = manifest.payload() | {"include": ["unknown"]}
    with pytest.raises(PageHandError) as exc:
        parse_manifest(json.dumps(bad).encode())
    assert _error(exc) == ErrorCode.STATE_CORRUPT


def test_split_bundle_rejects_magic_version_and_truncation() -> None:
    manifest = _manifest()
    encoded = manifest_bytes(manifest)
    blob = compose_bundle(manifest, salt=b"s" * 16, nonce=b"n" * 12, ciphertext=b"ct")
    assert split_bundle(blob)[0].kind == "state"
    with pytest.raises(PageHandError) as exc:
        split_bundle(b"XXXX" + blob[4:])
    assert _error(exc) == ErrorCode.STATE_CORRUPT
    with pytest.raises(PageHandError) as exc:
        split_bundle(blob[:10])
    assert _error(exc) == ErrorCode.STATE_CORRUPT
    with pytest.raises(PageHandError) as exc:
        split_bundle(blob[:4] + bytes([BUNDLE_VERSION + 1]) + blob[5:])
    assert _error(exc) == ErrorCode.STATE_VERSION_UNSUPPORTED
    with pytest.raises(PageHandError) as exc:
        compose_bundle(manifest, salt=b"s", nonce=b"n" * 12, ciphertext=b"ct")
    assert _error(exc) == ErrorCode.STATE_CORRUPT
    assert manifest_aad(encoded).startswith(b"pagehand:bundle:v1:")
    assert BUNDLE_MAGIC == b"PHB1"


def test_merge_bundle_and_subset() -> None:
    disk = StorageState(
        cookies=(Cookie(name="keep", value="k", domain="app.test"),),
        origins=(OriginStorage("https://app.test", {"a": "1"}),),
        idb=CarrierState(Carrier.PERSISTENT, ("disk-db",)),
    )
    incoming = StorageState(
        cookies=(Cookie(name="sid", value="s", domain="app.test"),),
        origins=(OriginStorage("https://app.test", {"b": "2"}),),
        caches=CarrierState(Carrier.PERSISTENT, ("cache",)),
    )
    merged = merge_bundle(disk, incoming)
    assert {cookie.name for cookie in merged.cookies} == {"keep", "sid"}
    assert merged.origins[0].local == {"a": "1", "b": "2"}
    assert merged.idb.persisted() and merged.caches.persisted()
    subset = state_subset(disk, ["cookies"])
    assert subset.cookies == disk.cookies
    assert subset.origins == ()
    assert not subset.idb.persisted()
    with pytest.raises(PageHandError) as exc:
        state_subset(disk, ["unknown"])
    assert _error(exc) == ErrorCode.TOOL_ACTION_INVALID
    assert payload_counts(disk)["cookies"] == 1


def test_manifest_invalid_shapes() -> None:
    manifest = _manifest()
    base = manifest.payload()
    cases = [
        {"format": "other"},
        {"kind": "other"},
        {"counts": "bad"},
        {"counts": {"cookies": True}},
        {"counts": {"cookies": 0}},
        {"include": "cookies"},
        {"created_ms": -1},
        {"profile_id": ""},
        {"name": ""},
    ]
    for patch in cases:
        payload = dict(base)
        payload.update(patch)
        with pytest.raises(PageHandError) as exc:
            parse_manifest(json.dumps(payload).encode())
        assert _error(exc) in {
            ErrorCode.STATE_CORRUPT,
            ErrorCode.STATE_VERSION_UNSUPPORTED,
        }
    assert parse_manifest(json.dumps(base | {"include": None}).encode()).include


def test_split_bundle_truncated_and_size_cap(tmp_path: Path) -> None:
    manifest = _manifest()
    blob = compose_bundle(manifest, salt=b"s" * 16, nonce=b"n" * 12, ciphertext=b"ct")
    with pytest.raises(PageHandError) as exc:
        split_bundle(blob[:20])
    assert _error(exc) == ErrorCode.STATE_CORRUPT
    header = 5 + 16 + 4 + len(manifest_bytes(manifest)) + 12
    with pytest.raises(PageHandError) as exc:
        split_bundle(blob[:header])
    assert _error(exc) == ErrorCode.STATE_CORRUPT
    huge = b"PHB1" + b"\x00" * (64 * 1024 * 1024 + 10)
    with pytest.raises(PageHandError) as exc:
        split_bundle(huge)
    assert _error(exc) == ErrorCode.STORAGE_TOO_LARGE


def test_fs_bundle_store_round_trip_jail_and_errors(tmp_path: Path) -> None:
    store = FsBundleStore(tmp_path / "bundles")
    written = store.write("b_1.bin", b"payload")
    assert Path(written).read_bytes() == b"payload"
    if os.name != "nt":
        assert Path(written).stat().st_mode & 0o777 == 0o600
    assert store.read("b_1.bin") == b"payload"
    with pytest.raises(PageHandError) as exc:
        store.read("absent.bin")
    assert _error(exc) == ErrorCode.TOOL_ACTION_INVALID
    with pytest.raises(PageHandError) as exc:
        store.write("../escape.bin", b"x")
    assert _error(exc) == ErrorCode.POLICY_BLOCKED
    with pytest.raises(PageHandError) as exc:
        store.write("bad-name", b"x")
    assert _error(exc) == ErrorCode.TOOL_ACTION_INVALID
    with pytest.raises(PageHandError) as exc:
        store.write("big.bin", b"x" * (64 * 1024 * 1024 + 1))
    assert _error(exc) == ErrorCode.STORAGE_TOO_LARGE
    path = tmp_path / "bundles" / "huge.bin"
    path.write_bytes(b"x" * (64 * 1024 * 1024 + 1))
    with pytest.raises(PageHandError) as exc:
        store.read("huge.bin")
    assert _error(exc) == ErrorCode.STORAGE_TOO_LARGE


def test_fs_bundle_write_and_read_os_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FsBundleStore(tmp_path / "bundles")
    real_open = Path.open

    def broken_open(self: Path, *args: object, **kwargs: object) -> object:
        if self.name.endswith(".tmp"):
            raise OSError("disk full")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", broken_open)
    with pytest.raises(PageHandError) as exc:
        store.write("b.bin", b"x")
    assert _error(exc) == ErrorCode.STATE_WRITE_FAILED
    monkeypatch.setattr(Path, "open", real_open)

    (tmp_path / "bundles").mkdir(exist_ok=True)
    (tmp_path / "bundles" / "c.bin").write_bytes(b"x")
    real_read = Path.read_bytes

    def broken_read(self: Path) -> bytes:
        raise OSError("boom")

    monkeypatch.setattr(Path, "read_bytes", broken_read)
    with pytest.raises(PageHandError) as exc:
        store.read("c.bin")
    assert _error(exc) == ErrorCode.STATE_CORRUPT
    monkeypatch.setattr(Path, "read_bytes", real_read)

    class _Unverified:
        def facts(self) -> BackendFacts:
            return BackendFacts("posix_mode", True, "injected")

        def harden(self, path: Path, kind: FileKind) -> FileSecurity:
            return FileSecurity("posix_mode", 0o600, True, 0o600, ())

        def verify(self, path: Path) -> FileSecurity:
            return FileSecurity("posix_mode", 0o600, False, 0o644, (), "no chmod")

    denied = FsBundleStore(tmp_path / "denied", secure=_Unverified())
    with pytest.raises(PageHandError) as exc:
        denied.write("d.bin", b"x")
    assert _error(exc) == ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert not (tmp_path / "denied" / "d.bin").exists()


def test_passphrase_kdf_rejects_short_secret() -> None:
    from pagehand.adapters.crypto.aead import derive_passphrase

    with pytest.raises(PageHandError) as exc:
        derive_passphrase(b"short", b"s" * 16)
    assert _error(exc) == ErrorCode.CONFIG_INVALID
