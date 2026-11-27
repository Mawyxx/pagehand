"""Durable NDJSON segment — first-append protection, no data loss, cap honesty.

The segment is created ``0600`` (POSIX) or with a protected DACL (Windows) *before*
the first byte; a pre-existing verified segment is never discarded when a later
harden/verify fails. Fake backends inject the failure, the real backend proves the
platform fact.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from pagehand.adapters.fs.network_disk import FILE_NAME, FsNetworkDisk
from pagehand.adapters.fs.secure_file import open_secure_file
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secure_file import FileKind
from pagehand.ports.secure_file import BackendFacts, FileSecurity
from tests.fakes.network import make_record


def _record(request_id: str = "r_1") -> object:
    return make_record(request_id, tab_id="tab_1")


def _accepting_harden(*_: object, **__: object) -> FileSecurity:
    return FileSecurity("posix_mode", 0o600, True, 0o600, ())


class _UnverifiedVerify:
    """Harden claims success; the independent read-back says otherwise."""

    def facts(self) -> BackendFacts:
        return BackendFacts("posix_mode", True, "injected")

    def harden(self, path: Path, kind: FileKind) -> FileSecurity:
        return _accepting_harden()

    def verify(self, path: Path) -> FileSecurity:
        return FileSecurity("posix_mode", 0o600, False, 0o644, (), "chmod denied")


class _NoBytesBeforeVerify:
    """The first read-back must see an empty leaf: no byte before proof."""

    def __init__(self) -> None:
        self.checks = 0

    def facts(self) -> BackendFacts:
        return BackendFacts("posix_mode", True, "injected")

    def harden(self, path: Path, kind: FileKind) -> FileSecurity:
        return _accepting_harden()

    def verify(self, path: Path) -> FileSecurity:
        self.checks += 1
        if self.checks == 1:
            assert path.stat().st_size == 0, "bytes landed before protection was verified"
        return FileSecurity("posix_mode", 0o600, True, 0o600, ())


class _DirDenied:
    def facts(self) -> BackendFacts:
        return BackendFacts("posix_mode", True, "injected")

    def harden(self, path: Path, kind: FileKind) -> FileSecurity:
        if kind is FileKind.DIR:
            raise PageHandError(ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED, "dir denied")
        return _accepting_harden()

    def verify(self, path: Path) -> FileSecurity:
        return _accepting_harden()


def _assert_private(path: Path, facts: FileSecurity) -> None:
    assert facts.verified is True
    mode = stat.S_IMODE(path.stat().st_mode)
    if os.name == "posix":
        assert facts.mechanism == "posix_mode"
        assert facts.mode == 0o600
        assert mode == 0o600
    else:
        assert facts.mechanism == "windows_acl"
        assert facts.mode is None
        assert any(label.startswith("S-1-5-18:") for label in facts.aces)
        assert mode & stat.S_IREAD


def test_first_append_creates_a_private_segment_before_bytes(tmp_path: Path) -> None:
    disk = FsNetworkDisk(tmp_path / "net", max_bytes=10_000)
    assert disk.append("s_1", _record()) is not None  # type: ignore[arg-type]
    target = disk.path
    assert target.name == FILE_NAME
    _assert_private(target, disk.security_facts())
    lines = target.read_bytes().splitlines()
    assert len(lines) == 1
    assert b'"request_id":"r_1"' in lines[0]


def test_first_read_back_happens_before_the_first_byte(tmp_path: Path) -> None:
    spy = _NoBytesBeforeVerify()
    disk = FsNetworkDisk(tmp_path / "net", max_bytes=10_000, secure=spy)
    disk.append("s_1", _record())  # type: ignore[arg-type]
    assert spy.checks >= 1
    assert disk.path.read_bytes()


def test_first_append_with_unproven_protection_removes_its_leaf(tmp_path: Path) -> None:
    disk = FsNetworkDisk(tmp_path / "net", max_bytes=10_000, secure=_UnverifiedVerify())
    with pytest.raises(PageHandError) as caught:
        disk.append("s_1", _record())  # type: ignore[arg-type]
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert caught.value.details["reason"] == "chmod denied"
    assert not disk.path.exists()
    assert list((tmp_path / "net").glob("*.ndjson")) == []


def test_preexisting_segment_is_preserved_when_later_harden_fails(tmp_path: Path) -> None:
    root = tmp_path / "net"
    real = open_secure_file()
    root.mkdir(parents=True)
    target = root / FILE_NAME
    target.write_bytes(b'{"request_id":"old"}\n')
    real.harden(target, FileKind.FILE)
    before = target.read_bytes()

    disk = FsNetworkDisk(root, max_bytes=10_000, secure=_UnverifiedVerify())
    with pytest.raises(PageHandError) as caught:
        disk.append("s_1", _record())  # type: ignore[arg-type]
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert target.read_bytes() == before


def test_append_to_a_verified_segment_keeps_both_lines(tmp_path: Path) -> None:
    root = tmp_path / "net"
    disk = FsNetworkDisk(root, max_bytes=10_000)
    disk.append("s_1", _record("r_1"))  # type: ignore[arg-type]
    disk.append("s_1", _record("r_2"))  # type: ignore[arg-type]
    lines = disk.path.read_bytes().splitlines()
    assert len(lines) == 2
    _assert_private(disk.path, disk.security_facts())


def test_first_line_over_the_cap_leaves_no_segment(tmp_path: Path) -> None:
    disk = FsNetworkDisk(tmp_path / "net", max_bytes=10)
    assert disk.append("s_1", _record()) is None  # type: ignore[arg-type]
    assert not disk.path.exists()


def test_cap_on_a_preexisting_segment_keeps_it(tmp_path: Path) -> None:
    root = tmp_path / "net"
    root.mkdir(parents=True)
    disk = FsNetworkDisk(root, max_bytes=10)
    disk.path.write_bytes(b'{"old":1}\n')
    assert disk.append("s_1", _record()) is None  # type: ignore[arg-type]
    assert disk.path.read_bytes() == b'{"old":1}\n'


def test_directory_harden_failure_is_named(tmp_path: Path) -> None:
    disk = FsNetworkDisk(tmp_path / "net", max_bytes=10_000, secure=_DirDenied())
    with pytest.raises(PageHandError) as caught:
        disk.append("s_1", _record())  # type: ignore[arg-type]
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED


@pytest.mark.parametrize("value", [True, 0, -1])
def test_invalid_max_bytes_is_config_invalid(tmp_path: Path, value: object) -> None:
    with pytest.raises(PageHandError) as caught:
        FsNetworkDisk(tmp_path, max_bytes=value)  # type: ignore[arg-type]
    assert caught.value.code is ErrorCode.CONFIG_INVALID


class _VerifiedThenDenied:
    """The pre-write read-back is proven; the post-write one is not."""

    def __init__(self) -> None:
        self.checks = 0

    def facts(self) -> BackendFacts:
        return BackendFacts("posix_mode", True, "injected")

    def harden(self, path: Path, kind: FileKind) -> FileSecurity:
        return _accepting_harden()

    def verify(self, path: Path) -> FileSecurity:
        self.checks += 1
        if self.checks == 1:
            return _accepting_harden()
        return FileSecurity("posix_mode", 0o600, False, 0o644, (), "post-write denied")


def test_post_write_unverified_preserves_the_old_segment(tmp_path: Path) -> None:
    root = tmp_path / "net"
    real = open_secure_file()
    root.mkdir(parents=True)
    target = root / FILE_NAME
    target.write_bytes(b'{"request_id":"old"}\n')
    real.harden(target, FileKind.FILE)
    before = target.read_bytes()

    disk = FsNetworkDisk(root, max_bytes=10_000, secure=_VerifiedThenDenied())
    with pytest.raises(PageHandError) as caught:
        disk.append("s_1", _record())  # type: ignore[arg-type]
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert caught.value.details["reason"] == "post-write denied"
    # The appended line stays in the file too: nothing is deleted after a write.
    assert target.read_bytes().startswith(before)


def test_append_oserror_is_named_and_removes_only_its_leaf(tmp_path: Path) -> None:
    class _FullDisk:
        def facts(self) -> BackendFacts:
            return BackendFacts("posix_mode", True, "injected")

        def harden(self, path: Path, kind: FileKind) -> FileSecurity:
            raise OSError(28, "No space left on device")

        def verify(self, path: Path) -> FileSecurity:
            return _accepting_harden()

    disk = FsNetworkDisk(tmp_path / "net", max_bytes=10_000, secure=_FullDisk())
    with pytest.raises(PageHandError) as caught:
        disk.append("s_1", _record())  # type: ignore[arg-type]
    assert caught.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    assert caught.value.details["reason"] == "No space left on device"
    assert not disk.path.exists()


def test_segment_bytes_skips_lines_without_a_session(tmp_path: Path) -> None:
    disk = FsNetworkDisk(tmp_path / "net", max_bytes=10_000)
    disk.append("", _record())  # type: ignore[arg-type]
    disk.path.write_bytes(disk.path.read_bytes() + b"not-json\n")
    assert disk.segment_bytes() == {}


def test_purge_without_a_cap_on_a_fresh_segment_is_a_noop(tmp_path: Path) -> None:
    disk = FsNetworkDisk(tmp_path / "net", max_bytes=10_000)
    disk.append("s_1", _record())  # type: ignore[arg-type]
    report = disk.purge(older_than_ms=10**12, now_ms=0, max_bytes=None)
    assert (report.removed, report.bytes) == (0, 0)
    assert disk.path.exists()


def test_purge_keeps_a_partial_trailing_line(tmp_path: Path) -> None:
    root = tmp_path / "net"
    disk = FsNetworkDisk(root, max_bytes=10_000)
    root.mkdir(parents=True)
    disk.path.write_bytes(b'{"session_id":"s_1"}\n{"partial":1}')
    report = disk.purge(older_than_ms=10**12, now_ms=0, max_bytes=1)
    assert report.removed == 1
    assert disk.path.read_bytes() == b'{"partial":1}'


def test_purge_unlink_and_replay_read_errors_are_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_unlink = Path.unlink

    def deny_unlink(self: Path, *args: object, **kwargs: object) -> None:
        if self.name == FILE_NAME:
            raise OSError(13, "denied")
        real_unlink(self, *args, **kwargs)

    disk = FsNetworkDisk(tmp_path / "net", max_bytes=10_000)
    disk.append("s_1", _record())  # type: ignore[arg-type]
    monkeypatch.setattr(Path, "unlink", deny_unlink)
    with pytest.raises(PageHandError) as caught:
        disk.purge(older_than_ms=1, now_ms=2**62)
    assert caught.value.code is ErrorCode.ARTIFACT_WRITE_FAILED

    real_read = Path.read_bytes

    def deny_read(self: Path) -> bytes:
        if self.name == FILE_NAME:
            raise OSError(5, "read denied")
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", deny_read)
    with pytest.raises(PageHandError) as caught:
        disk.clear_segment("s_1")
    assert caught.value.code is ErrorCode.ARTIFACT_WRITE_FAILED


def test_rewrite_failure_preserves_the_segment(tmp_path: Path) -> None:
    root = tmp_path / "net"
    real = open_secure_file()
    root.mkdir(parents=True)
    target = root / FILE_NAME
    target.write_bytes(b'{"session_id":"s_1"}\n{"session_id":"s_2"}\n')
    real.harden(target, FileKind.FILE)
    before = target.read_bytes()

    disk = FsNetworkDisk(root, max_bytes=10_000, secure=_UnverifiedVerify())
    with pytest.raises(PageHandError) as caught:
        disk.clear_segment("s_1")
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert target.read_bytes() == before
    assert list(root.glob(".network-*.tmp")) == []


def test_rewrite_temp_creation_error_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pagehand.adapters.fs import network_disk as module

    root = tmp_path / "net"
    disk = FsNetworkDisk(root, max_bytes=10_000)
    disk.append("s_1", _record())  # type: ignore[arg-type]
    before = disk.path.read_bytes()

    def denied(*args: object, **kwargs: object) -> tuple[int, str]:
        raise OSError(28, "no temp")

    monkeypatch.setattr(module.tempfile, "mkstemp", denied)
    with pytest.raises(PageHandError) as caught:
        disk.clear_segment("s_1")
    assert caught.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    assert disk.path.read_bytes() == before


def test_accessors_and_segment_totals(tmp_path: Path) -> None:
    disk = FsNetworkDisk(tmp_path / "net", max_bytes=10_000)
    assert disk.max_bytes == 10_000
    disk.append("s_1", _record())  # type: ignore[arg-type]
    disk.append("s_2", _record("r_2"))  # type: ignore[arg-type]
    totals = disk.segment_bytes()
    assert totals["s_1"] > 0 and totals["s_2"] > 0


def test_clear_of_an_absent_segment_is_a_noop(tmp_path: Path) -> None:
    disk = FsNetworkDisk(tmp_path / "net", max_bytes=10_000)
    disk.append("s_1", _record())  # type: ignore[arg-type]
    before = disk.path.read_bytes()
    report = disk.clear_segment("s_missing")
    assert (report.removed, report.bytes) == (0, 0)
    assert disk.path.read_bytes() == before


def test_purge_absent_and_expired_file(tmp_path: Path) -> None:
    disk = FsNetworkDisk(tmp_path / "net", max_bytes=10_000)
    assert disk.purge(older_than_ms=1, now_ms=2**62).removed == 0
    disk.append("s_1", _record())  # type: ignore[arg-type]
    report = disk.purge(older_than_ms=1, now_ms=2**62)
    assert report.removed == 1
    assert not disk.path.exists()


def test_purge_removes_every_newline_line_and_keeps_a_lone_partial(tmp_path: Path) -> None:
    root = tmp_path / "net"
    root.mkdir(parents=True)
    disk = FsNetworkDisk(root, max_bytes=10_000)
    disk.path.write_bytes(b'{"session_id":"s_1"}\n{"session_id":"s_2"}\n')
    report = disk.purge(older_than_ms=10**12, now_ms=0, max_bytes=1)
    assert report.removed == 2
    assert disk.path.read_bytes() == b""

    disk.path.write_bytes(b'{"partial":1}')
    partial = disk.purge(older_than_ms=10**12, now_ms=0, max_bytes=1)
    assert partial.removed == 0
    assert disk.path.read_bytes() == b'{"partial":1}'


def test_rewrite_fails_before_the_temp_exists(tmp_path: Path) -> None:
    class _RootDenied:
        def facts(self) -> BackendFacts:
            return BackendFacts("posix_mode", True, "injected")

        def harden(self, path: Path, kind: FileKind) -> FileSecurity:
            if kind is FileKind.DIR:
                raise PageHandError(ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED, "root denied")
            return _accepting_harden()

        def verify(self, path: Path) -> FileSecurity:
            return _accepting_harden()

    root = tmp_path / "net"
    disk = FsNetworkDisk(root, max_bytes=10_000, secure=_RootDenied())
    root.mkdir(parents=True)
    disk.path.write_bytes(b'{"session_id":"s_1"}\n')
    with pytest.raises(PageHandError) as caught:
        disk.clear_segment("s_1")
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert list(root.glob(".network-*.tmp")) == []


def test_rewrite_oserror_after_temp_exists_discards_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pagehand.adapters.fs import network_disk as module

    root = tmp_path / "net"
    disk = FsNetworkDisk(root, max_bytes=10_000)
    disk.append("s_1", _record())  # type: ignore[arg-type]
    before = disk.path.read_bytes()

    def denied(_fd: int) -> None:
        raise OSError(5, "fsync denied")

    monkeypatch.setattr(module.os, "fsync", denied)
    with pytest.raises(PageHandError) as caught:
        disk.clear_segment("s_1")
    assert caught.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    assert disk.path.read_bytes() == before
    assert list(root.glob(".network-*.tmp")) == []


def test_rewrite_harden_failure_discards_the_temp(tmp_path: Path) -> None:
    class _TempDenied:
        def facts(self) -> BackendFacts:
            return BackendFacts("posix_mode", True, "injected")

        def harden(self, path: Path, kind: FileKind) -> FileSecurity:
            if path.suffix == ".tmp":
                raise PageHandError(ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED, "temp denied")
            return _accepting_harden()

        def verify(self, path: Path) -> FileSecurity:
            return _accepting_harden()

    root = tmp_path / "net"
    disk = FsNetworkDisk(root, max_bytes=10_000, secure=_TempDenied())
    root.mkdir(parents=True)
    disk.path.write_bytes(b'{"session_id":"s_1"}\n')
    before = disk.path.read_bytes()
    with pytest.raises(PageHandError) as caught:
        disk.clear_segment("s_1")
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert disk.path.read_bytes() == before
    assert list(root.glob(".network-*.tmp")) == []
