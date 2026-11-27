"""POSIX secure-file backend — real 0600/0700, append, truthful verify, fail-closed.

The platform branch is an honest fact, not a skip: on POSIX the exact mode is
asserted; on Windows the same adapter must refuse to claim a mode it cannot verify.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from pagehand.adapters.fs.secure_file import PosixSecureFile, discard, open_secure_file
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secure_file import FileKind


def test_file_hardening_is_real_0600_or_fails_closed(tmp_path: Path) -> None:
    secure = PosixSecureFile()
    target = tmp_path / "secret.bin"
    target.write_bytes(b"payload")
    if os.name == "posix":
        facts = secure.harden(target, FileKind.FILE)
        assert facts.verified is True
        assert facts.mechanism == "posix_mode"
        assert facts.mode == 0o600
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
        assert target.read_bytes() == b"payload"
    else:
        with pytest.raises(PageHandError) as caught:
            secure.harden(target, FileKind.FILE)
        assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
        assert "not private" in str(caught.value.details["reason"])


def test_directory_hardening_is_real_0700_or_fails_closed(tmp_path: Path) -> None:
    secure = PosixSecureFile()
    target = tmp_path / "private"
    if os.name == "posix":
        facts = secure.harden(target, FileKind.DIR)
        assert facts.verified is True
        assert facts.mode == 0o700
        assert stat.S_IMODE(target.stat().st_mode) == 0o700
        assert target.is_dir()
    else:
        with pytest.raises(PageHandError) as caught:
            secure.harden(target, FileKind.DIR)
        assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
        assert not target.exists()


def test_append_preserves_existing_bytes_and_mode(tmp_path: Path) -> None:
    secure = PosixSecureFile()
    target = tmp_path / "segment.ndjson"
    target.write_bytes(b'{"a":1}\n')
    if os.name == "posix":
        secure.harden(target, FileKind.FILE)
        with target.open("ab") as stream:
            stream.write(b'{"a":2}\n')
        facts = secure.verify(target)
        assert facts.verified is True
        assert facts.mode == 0o600
        assert target.read_bytes() == b'{"a":1}\n{"a":2}\n'
    else:
        with target.open("ab") as stream:
            stream.write(b'{"a":2}\n')
        facts = secure.verify(target)
        assert facts.verified is False
        assert facts.mode is not None
        assert target.read_bytes() == b'{"a":1}\n{"a":2}\n'


def test_verify_reports_the_observed_mode_and_harden_refuses_a_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secure = PosixSecureFile()
    target = tmp_path / "loose.bin"
    target.write_bytes(b"x")
    if os.name == "posix":
        target.chmod(0o644)
        observed = secure.verify(target)
        assert observed.verified is False
        assert observed.mode == 0o644
        assert observed.reason is not None

        real_fchmod = os.fchmod

        def denied(_fd: int, _mode: int) -> None:
            return None

        monkeypatch.setattr(os, "fchmod", denied)
        with pytest.raises(PageHandError) as caught:
            secure.harden(target, FileKind.FILE)
        assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
        monkeypatch.setattr(os, "fchmod", real_fchmod)
    else:
        observed = secure.verify(target)
        assert observed.verified is False
        assert observed.mode is not None
        assert observed.reason is not None
        with pytest.raises(PageHandError) as caught:
            secure.harden(target, FileKind.FILE)
        assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED


def test_missing_path_verify_and_discard_are_fail_closed(tmp_path: Path) -> None:
    secure = PosixSecureFile()
    with pytest.raises(PageHandError) as caught:
        secure.verify(tmp_path / "absent.bin")
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED

    present = tmp_path / "present.bin"
    present.write_bytes(b"x")
    discard(present, tmp_path / "absent.bin")
    assert not present.exists()


def test_created_leaf_is_removed_when_apply_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secure = PosixSecureFile()
    target = tmp_path / "created.bin"

    def denied(self: PosixSecureFile, path: Path, kind: FileKind, mode: int) -> None:
        raise OSError("denied")

    monkeypatch.setattr(PosixSecureFile, "_apply", denied)
    with pytest.raises(PageHandError) as caught:
        secure.harden(target, FileKind.FILE)
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert not target.exists()


def test_platform_selection_and_backend_facts(tmp_path: Path) -> None:
    backend = open_secure_file()
    facts = backend.facts()
    expected = "windows_acl" if os.name == "nt" else "posix_mode"
    assert facts.mechanism == expected
    assert facts.available is True
    assert PosixSecureFile().facts().available is (os.name == "posix")
