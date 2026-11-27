"""Unit — local secret source and env passphrase: jail, size, fail closed."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from pagehand.adapters.fs.secure_file import default_secure_file
from pagehand.adapters.system.passphrase import EnvPassphrase
from pagehand.adapters.system.secrets import LocalSecretSource
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secret import MAX_SECRET_VALUE_BYTES
from pagehand.domain.secure_file import FileKind


def _error(exc: pytest.ExceptionInfo[PageHandError]) -> ErrorCode:
    return exc.value.code


def _hardened_file(path: Path, data: bytes) -> None:
    """Create a secret leaf with proven protection (the read path verifies it)."""
    path.write_bytes(data)
    default_secure_file().harden(path, FileKind.FILE)


def test_env_secret_success_and_empty(tmp_path: Path) -> None:
    source = LocalSecretSource({"PAGEHAND_SECRET_SITE_PASSWORD": "hunter2"}, tmp_path / "secrets")
    assert source.resolve(source="env", ref="PAGEHAND_SECRET_SITE_PASSWORD") == b"hunter2"
    with pytest.raises(PageHandError) as exc:
        source.resolve(source="env", ref="PAGEHAND_SECRET_MISSING")
    assert _error(exc) == ErrorCode.SECRET_HANDLE_INVALID
    with pytest.raises(PageHandError) as exc:
        source.resolve(source="env", ref="../escape")
    assert _error(exc) == ErrorCode.TOOL_ACTION_INVALID


def test_env_secret_refuses_non_allowlisted_and_master_names(tmp_path: Path) -> None:
    source = LocalSecretSource(
        {"SITE_PASSWORD": "hunter2", "PAGEHAND_MASTER_KEY": "x"},
        tmp_path / "secrets",
    )
    with pytest.raises(PageHandError) as outside:
        source.resolve(source="env", ref="SITE_PASSWORD")
    assert _error(outside) == ErrorCode.POLICY_BLOCKED
    with pytest.raises(PageHandError) as master:
        source.resolve(source="env", ref="PAGEHAND_MASTER_KEY")
    assert _error(master) == ErrorCode.POLICY_BLOCKED
    assert "hunter2" not in str(outside.value.details)


def test_file_secret_success_missing_and_jail(tmp_path: Path) -> None:
    root = tmp_path / "secrets"
    root.mkdir()
    _hardened_file(root / "pw.txt", b"file-secret")
    source = LocalSecretSource({}, root)
    assert source.resolve(source="file", ref="pw.txt") == b"file-secret"
    with pytest.raises(PageHandError) as exc:
        source.resolve(source="file", ref="absent.txt")
    assert _error(exc) == ErrorCode.SECRET_HANDLE_INVALID
    with pytest.raises(PageHandError) as exc:
        source.resolve(source="file", ref="../escape.txt")
    assert _error(exc) == ErrorCode.POLICY_BLOCKED
    with pytest.raises(PageHandError) as exc:
        source.resolve(source="file", ref="a/b.txt")
    assert _error(exc) == ErrorCode.POLICY_BLOCKED
    with pytest.raises(PageHandError) as exc:
        source.resolve(source="file", ref="bad name")
    assert _error(exc) == ErrorCode.TOOL_ACTION_INVALID
    if os.name != "nt":
        assert root.stat().st_mode & 0o777 == 0o700


def test_prompt_and_unknown_source_are_named(tmp_path: Path) -> None:
    source = LocalSecretSource({}, tmp_path / "secrets")
    with pytest.raises(PageHandError) as exc:
        source.resolve(source="prompt", ref="X")
    assert _error(exc) == ErrorCode.HANDOFF_UNAVAILABLE
    with pytest.raises(PageHandError) as exc:
        source.resolve(source="vault", ref="X")
    assert _error(exc) == ErrorCode.TOOL_ACTION_INVALID


def test_oversized_file_is_storage_too_large(tmp_path: Path) -> None:
    root = tmp_path / "secrets"
    root.mkdir()
    _hardened_file(root / "big.txt", b"x" * (MAX_SECRET_VALUE_BYTES + 1))
    source = LocalSecretSource({}, root)
    with pytest.raises(PageHandError) as exc:
        source.resolve(source="file", ref="big.txt")
    assert _error(exc) == ErrorCode.STORAGE_TOO_LARGE


def test_non_private_secret_file_is_refused_before_read(tmp_path: Path) -> None:
    root = tmp_path / "secrets"
    root.mkdir()
    (root / "loose.txt").write_text("file-secret", encoding="utf-8")
    if os.name != "nt":
        (root / "loose.txt").chmod(0o644)
    source = LocalSecretSource({}, root)
    with pytest.raises(PageHandError) as exc:
        source.resolve(source="file", ref="loose.txt")
    assert _error(exc) == ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert exc.value.details["reason"]
    assert "file-secret" not in str(exc.value.details)


def test_secret_file_that_is_a_directory_is_named(tmp_path: Path) -> None:
    root = tmp_path / "secrets"
    root.mkdir()
    (root / "entry.txt").mkdir()
    default_secure_file().harden(root / "entry.txt", FileKind.DIR)
    source = LocalSecretSource({}, root)
    with pytest.raises(PageHandError) as exc:
        source.resolve(source="file", ref="entry.txt")
    assert _error(exc) == ErrorCode.SECRET_HANDLE_INVALID


def test_env_passphrase_success_default_and_short() -> None:
    source = EnvPassphrase({"PAGEHAND_PASSPHRASE": "default-pass", "ALT": "alt-passphrase"})
    assert source.resolve(None) == b"default-pass"
    assert source.resolve("ALT") == b"alt-passphrase"
    with pytest.raises(PageHandError) as exc:
        source.resolve("MISSING")
    assert _error(exc) == ErrorCode.CONFIG_INVALID
    with pytest.raises(PageHandError) as exc:
        source.resolve("bad-name")
    assert _error(exc) == ErrorCode.TOOL_ACTION_INVALID
    short = EnvPassphrase({"PAGEHAND_PASSPHRASE": "short"})
    with pytest.raises(PageHandError) as exc:
        short.resolve(None)
    assert _error(exc) == ErrorCode.CONFIG_INVALID
