"""M3-S1 supplementary — key backend fallbacks and fail-closed error branches."""

from __future__ import annotations

import base64
import os
from pathlib import Path

import pytest

from pagehand.adapters.crypto.keys import (
    EncryptedFileBackend,
    EnvBackend,
    KeyringBackend,
    _decode_secret,
    build_backend,
)
from pagehand.adapters.fs.secure_file import default_secure_file
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secure_file import FileKind

_KEY = bytes(range(1, 33))
_SECRET = base64.urlsafe_b64encode(_KEY).decode()


def test_decode_secret_accepts_hex_and_rejects_empty() -> None:
    assert _decode_secret(_KEY.hex()) == _KEY
    assert _decode_secret(_SECRET) == _KEY
    with pytest.raises(PageHandError) as exc:
        _decode_secret("")
    assert exc.value.code is ErrorCode.CONFIG_INVALID


def test_env_backend_reports_missing_or_short_master() -> None:
    missing = EnvBackend({"PAGEHAND_DEV_KEYS": "1"})
    assert missing.available() is False
    assert "MASTER_KEY" in missing.reason()
    short = EnvBackend({"PAGEHAND_DEV_KEYS": "1", "PAGEHAND_MASTER_KEY": "c2hvcnQ="})
    assert short.available() is False
    assert "32 bytes" in short.reason() or "not 32" in short.reason()
    with pytest.raises(PageHandError) as denied:
        short.unwrap(b"x" * 20, aad=b"a", key_id="k")
    assert denied.value.code is ErrorCode.KEY_BACKEND_UNAVAILABLE


def test_keyring_backend_reports_external_errors_and_bad_secrets() -> None:
    def raises(_service: str, _user: str) -> object:
        raise RuntimeError("backend exploded")

    broken = KeyringBackend(raises)
    assert broken.available() is False
    assert "backend error" in broken.reason()
    with pytest.raises(PageHandError) as exc:
        broken.new_dek()
    assert exc.value.code is ErrorCode.KEYRING_UNAVAILABLE
    with pytest.raises(PageHandError):
        broken.wrap(b"x" * 32, aad=b"a")
    with pytest.raises(PageHandError):
        broken.unwrap(b"x" * 20, aad=b"a", key_id="k")

    empty = KeyringBackend(lambda service, user: None)
    assert empty.available() is False
    short = KeyringBackend(lambda service, user: "c2hvcnQ=")
    assert short.available() is False
    assert "32 bytes" in short.reason()


def test_encrypted_file_survives_unreadable_and_unwritable_paths(tmp_path: Path) -> None:
    directory = tmp_path / "keys"
    directory.mkdir()
    (directory / "master.key.enc").mkdir()
    # A directory whose protection is proven still cannot be read as a key file.
    default_secure_file().harden(directory / "master.key.enc", FileKind.DIR)
    unreadable = EncryptedFileBackend(directory, {"PAGEHAND_MASTER_KEY": _SECRET})
    assert unreadable.available() is False
    assert "unreadable" in unreadable.reason()

    blocker = tmp_path / "blocked"
    blocker.write_text("not a directory", encoding="utf-8")
    unwritable = EncryptedFileBackend(blocker / "keys", {"PAGEHAND_MASTER_KEY": _SECRET})
    assert unwritable.available() is False


def test_non_private_key_file_is_never_read(tmp_path: Path) -> None:
    root = tmp_path / "keys"
    root.mkdir()
    key_file = root / "master.key.enc"
    key_file.write_bytes(b"x" * 40)
    if os.name != "nt":
        key_file.chmod(0o644)
    backend = EncryptedFileBackend(root, {"PAGEHAND_MASTER_KEY": _SECRET})
    assert backend.available() is False
    assert "unverified" in backend.reason()
    with pytest.raises(PageHandError) as exc:
        backend.new_dek()
    assert exc.value.code is ErrorCode.KEY_BACKEND_UNAVAILABLE


def test_short_verified_key_file_is_reported_corrupt(tmp_path: Path) -> None:
    root = tmp_path / "keys"
    root.mkdir()
    key_file = root / "master.key.enc"
    key_file.write_bytes(b"short")
    default_secure_file().harden(key_file, FileKind.FILE)
    backend = EncryptedFileBackend(root, {"PAGEHAND_MASTER_KEY": _SECRET})
    assert backend.available() is False
    assert "unreadable" in backend.reason()


def test_build_backend_rejects_prod_dev_keys_and_lists_exhausted_chain(tmp_path: Path) -> None:
    with pytest.raises(PageHandError) as prod:
        build_backend(
            env={"PAGEHAND_APP_ENV": "production", "PAGEHAND_DEV_KEYS": "1"},
            key_root=tmp_path,
            get_password=lambda service, user: None,
        )
    assert prod.value.code is ErrorCode.CONFIG_INVALID

    with pytest.raises(PageHandError) as env_only:
        build_backend(
            env={"PAGEHAND_DEV_KEYS": "1"},
            key_root=tmp_path,
            prefer="env",
            get_password=lambda service, user: None,
        )
    assert env_only.value.code is ErrorCode.KEY_BACKEND_UNAVAILABLE
    reasons = env_only.value.details["reasons"]
    assert any("PAGEHAND_MASTER_KEY" in str(reason) for reason in reasons)

    with pytest.raises(PageHandError) as file_only:
        build_backend(
            env={},
            key_root=tmp_path / "missing",
            prefer="encrypted_file",
            get_password=lambda service, user: None,
        )
    assert file_only.value.code is ErrorCode.KEY_BACKEND_UNAVAILABLE
