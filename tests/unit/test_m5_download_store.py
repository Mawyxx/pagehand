"""M5-D1 — filesystem download jail (T-1021…T-1052 store half).

Frozen lock: ``design/TDD-LOCK-DOWNLOADS.md`` sections D/E/G. Every assertion is
an observable filesystem fact: exact bytes/sha256, the returned verified
protection, absence of a partial leaf, and the counts read back from disk. The
application half (claim/state/audit/idempotent return) is D3; this file proves
the store contract only.
"""

from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import tempfile
from pathlib import Path

import pytest

from pagehand.adapters.fs import download_jail, download_links, download_publish
from pagehand.adapters.fs import downloads as download_store
from pagehand.adapters.fs.download_jail import probe_path
from pagehand.adapters.fs.downloads import FsDownloadStore
from pagehand.adapters.fs.secure_file import default_secure_file
from pagehand.domain.download_name import candidate_name, profile_key
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secure_file import ADMINISTRATORS_SID, FILE_ALL_ACCESS, SYSTEM_SID, FileKind
from pagehand.ports.downloads import SavedDownload
from pagehand.ports.secure_file import BackendFacts, FileSecurity

DAY_MS = 24 * 60 * 60 * 1000
KEY_A = profile_key("profile-a")
KEY_B = profile_key("profile-b")


def _store(tmp_path: Path, **overrides: int) -> FsDownloadStore:
    caps: dict[str, int] = {
        "max_bytes": 1_000_000,
        "max_files": 10,
        "quota_bytes": 10_000_000,
        "retention_ms": 7 * DAY_MS,
        "staging_ttl_ms": DAY_MS,
    }
    caps.update(overrides)
    return FsDownloadStore(tmp_path / "downloads", **caps)


def _save(
    store: FsDownloadStore,
    key: str,
    session: str,
    download: str,
    name: str,
    body: bytes,
    *,
    overwrite: bool = False,
) -> SavedDownload:
    temp = Path(store.temp_path(key, session, download))
    temp.write_bytes(body)
    return store.publish(str(temp), key, session, name, overwrite=overwrite)


def _symlink_stat() -> os.stat_result:
    return os.stat_result((stat.S_IFLNK | 0o777, 0, 0, 1, 0, 0, 0, 0, 0, 0))


def _age(path: Path, mtime_ms: int) -> None:
    seconds = mtime_ms // 1000
    os.utime(path, (seconds, seconds))


class _AcceptedAcl:
    """A protected-DACL read-back: owner + SYSTEM + Administrators, all explicit."""

    def facts(self) -> BackendFacts:
        return BackendFacts("windows_acl", True, "injected protected DACL")

    def _accepted(self) -> FileSecurity:
        return FileSecurity(
            mechanism="windows_acl",
            requested=FILE_ALL_ACCESS,
            verified=True,
            mode=None,
            aces=(
                "S-1-5-21-1000-2000-3000-1001:001f01ff:ALLOW:explicit",
                f"{SYSTEM_SID}:001f01ff:ALLOW:explicit",
                f"{ADMINISTRATORS_SID}:001f01ff:ALLOW:explicit",
            ),
        )

    def harden(self, path: Path, kind: FileKind) -> FileSecurity:
        return self._accepted()

    def verify(self, path: Path) -> FileSecurity:
        return self._accepted()


class _RejectingAcl(_AcceptedAcl):
    """Dirs and temp leaves pass; the published leaf's read-back is unproven."""

    def verify(self, path: Path) -> FileSecurity:
        if path.is_dir() or path.name.startswith(".part-"):
            return self._accepted()
        return FileSecurity(
            mechanism="windows_acl",
            requested=FILE_ALL_ACCESS,
            verified=False,
            mode=None,
            aces=("S-1-5-21-1000-2000-3000-1002:001f01ff:ALLOW:inherited",),
            reason="injected ACL failure",
        )


def test_t_1021_publish_is_exact_and_verified(tmp_path: Path) -> None:
    store = _store(tmp_path)
    body = bytes(range(256)) * 16
    saved = _save(store, KEY_A, "s_1", "d_1", "report.bin", body)
    path = Path(saved.path)
    assert path.parent == (store.root / KEY_A / "s_1")
    assert path.name == "report.bin"
    assert path.read_bytes() == body
    assert saved.bytes == len(body) == 4096
    assert saved.sha256 == hashlib.sha256(body).hexdigest()
    assert saved.security.verified is True
    probe = store.probe(saved.path)
    assert (probe.exists, probe.regular, probe.symlink, probe.bytes) == (True, True, False, 4096)


def test_t_1022_failed_publish_leaves_no_leaf_and_is_retryable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    session = store.root / KEY_A / "s_1"
    body = b"payload"

    def denied(_source: Path, _target: Path) -> None:
        raise OSError("injected replace failure")

    monkeypatch.setattr("pagehand.adapters.fs.download_publish._replace", denied)
    with pytest.raises(PageHandError) as caught:
        _save(store, KEY_A, "s_1", "d_1", "report.bin", body)
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED
    assert list(session.glob(".part-*")) == []
    assert not (session / "report.bin").exists()

    def replaced(source: Path, target: Path) -> None:
        source.replace(target)

    monkeypatch.setattr("pagehand.adapters.fs.download_publish._replace", replaced)
    saved = _save(store, KEY_A, "s_1", "d_1", "report.bin", body)
    assert Path(saved.path).read_bytes() == body


def test_t_1022_harden_failure_is_named_and_cleans_the_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    session = store.root / KEY_A / "s_1"

    def denied(_secure: object, _path: Path) -> FileSecurity:
        raise PageHandError(ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED, "injected harden failure")

    monkeypatch.setattr("pagehand.adapters.fs.download_publish.harden_file", denied)
    with pytest.raises(PageHandError) as caught:
        _save(store, KEY_A, "s_1", "d_1", "report.bin", b"x")
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    assert list(session.glob(".part-*")) == []
    assert not (session / "report.bin").exists()

    monkeypatch.undo()
    saved = _save(store, KEY_A, "s_1", "d_1", "report.bin", b"x")
    assert Path(saved.path).read_bytes() == b"x"


def test_t_1024_collisions_and_explicit_overwrite(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first = _save(store, KEY_A, "s_1", "d_1", "name.txt", b"one")
    second = _save(store, KEY_A, "s_1", "d_2", "name.txt", b"two")
    assert first.filename == "name.txt"
    assert second.filename == "name (1).txt"
    assert Path(first.path).read_bytes() == b"one"
    assert Path(second.path).read_bytes() == b"two"

    replaced = _save(store, KEY_A, "s_1", "d_3", "name.txt", b"three", overwrite=True)
    assert replaced.filename == "name.txt"
    assert Path(replaced.path).read_bytes() == b"three"
    assert Path(second.path).read_bytes() == b"two"


def test_t_1024_overwrite_refuses_non_regular_and_foreign_temp(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = store.root / KEY_A / "s_1"
    _save(store, KEY_A, "s_1", "d_1", "keep.txt", b"keep")
    (session / "blocked").mkdir()

    temp = Path(store.temp_path(KEY_A, "s_1", "d_2"))
    temp.write_bytes(b"x")
    with pytest.raises(PageHandError) as refused:
        store.publish(str(temp), KEY_A, "s_1", "blocked", overwrite=True)
    assert refused.value.code is ErrorCode.DOWNLOAD_PATH_INVALID
    assert (session / "blocked").is_dir()
    assert (session / "keep.txt").read_bytes() == b"keep"

    foreign = Path(store.temp_path(KEY_A, "s_2", "d_3"))
    foreign.write_bytes(b"y")
    with pytest.raises(PageHandError) as owned:
        store.publish(str(foreign), KEY_A, "s_1", "keep.txt", overwrite=True)
    assert owned.value.code is ErrorCode.DOWNLOAD_PATH_INVALID
    assert (session / "keep.txt").read_bytes() == b"keep"


def test_t_1026_traversal_absolute_and_separator_names_never_escape(tmp_path: Path) -> None:
    store = _store(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    session = store.root / KEY_A / "s_1"
    hostile = ("../escape.txt", "/abs/x.txt", "..\\x.txt", "C:\\x.txt", "..", ".", "a/b.txt")
    for index, name in enumerate(hostile):
        temp = Path(store.temp_path(KEY_A, "s_1", f"d_{index}"))
        temp.write_bytes(b"x")
        with pytest.raises(PageHandError) as caught:
            store.publish(str(temp), KEY_A, "s_1", name)
        assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID
        assert list(outside.iterdir()) == []
        assert list(session.glob(".part-*")) == []
    assert not (tmp_path / "escape.txt").exists()


def test_t_1026_symlinked_target_is_refused_not_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    target = store.root / KEY_A / "s_1" / "evil.txt"
    real = download_publish.lstat_or_none

    def patched(path: Path) -> os.stat_result | None:
        if Path(path) == target:
            return _symlink_stat()
        return real(path)

    monkeypatch.setattr("pagehand.adapters.fs.download_publish.lstat_or_none", patched)
    with pytest.raises(PageHandError) as caught:
        _save(store, KEY_A, "s_1", "d_1", "evil.txt", b"x")
    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID
    assert not target.exists()


def test_t_1026_symlinked_session_directory_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    session = store.root / KEY_A / "s_1"
    real = download_jail.lstat_or_none

    def patched(path: Path) -> os.stat_result | None:
        if Path(path) == session:
            return _symlink_stat()
        return real(path)

    monkeypatch.setattr("pagehand.adapters.fs.download_jail.lstat_or_none", patched)
    with pytest.raises(PageHandError) as caught:
        store.temp_path(KEY_A, "s_1", "d_1")
    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID
    assert not session.exists()


def test_t_1026_probe_names_a_symlink_without_following(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "link"
    real = download_jail.lstat_or_none

    def patched(path: Path) -> os.stat_result | None:
        if Path(path) == target:
            return _symlink_stat()
        return real(path)

    monkeypatch.setattr("pagehand.adapters.fs.download_jail.lstat_or_none", patched)
    facts = probe_path(target)
    assert (facts.exists, facts.regular, facts.symlink, facts.bytes) == (True, False, True, None)


def test_t_1032_store_byte_cap_boundary(tmp_path: Path) -> None:
    store = _store(tmp_path, max_bytes=8)
    under = _save(store, KEY_A, "s_1", "d_1", "a.bin", b"x" * 7)
    exact = _save(store, KEY_A, "s_1", "d_2", "b.bin", b"x" * 8)
    assert under.bytes == 7 and exact.bytes == 8
    with pytest.raises(PageHandError) as caught:
        _save(store, KEY_A, "s_1", "d_3", "c.bin", b"x" * 9)
    assert caught.value.code is ErrorCode.DOWNLOAD_TOO_LARGE
    assert caught.value.details["bytes"] == 9
    assert not (store.root / KEY_A / "s_1" / "c.bin").exists()
    assert list((store.root / KEY_A / "s_1").glob(".part-*")) == []


def test_t_1033_usage_counts_files_and_never_evicts(tmp_path: Path) -> None:
    store = _store(tmp_path, max_files=2)
    for index in range(3):
        _save(store, KEY_A, "s_1", f"d_{index}", "same.bin", b"x")
    paths = sorted((store.root / KEY_A / "s_1").glob("same*"))
    assert [path.name for path in paths] == ["same (1).bin", "same (2).bin", "same.bin"]
    assert all(path.exists() for path in paths)
    usage = store.usage(KEY_A, "s_1")
    assert usage.published_files == 3
    assert usage.published_bytes == 3


def test_t_1034_usage_published_and_staging_are_disjoint(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _save(store, KEY_A, "s_1", "d_1", "one.bin", b"a" * 1000)
    _save(store, KEY_A, "s_1", "d_2", "two.bin", b"b" * 2000)
    part = Path(store.temp_path(KEY_A, "s_1", "d_stage"))
    part.write_bytes(b"c" * 300)
    epoch = Path(store.prepare_staging(KEY_A, "s_1", 0))
    (epoch / "body").write_bytes(b"d" * 400)

    usage = store.usage(KEY_A, "s_1")
    assert usage.published_files == 2
    assert usage.published_bytes == 3000
    assert usage.staging_files == 2
    assert usage.staging_bytes == 700
    assert usage.published_bytes + usage.staging_bytes == 3700


def test_t_1035_staging_is_not_free_space(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _save(store, KEY_A, "s_1", "d_1", "saved.bin", b"s" * 50)
    epoch = Path(store.prepare_staging(KEY_A, "s_1", 3))
    (epoch / "engine.bin").write_bytes(b"e" * 500)
    usage = store.usage(KEY_A, "s_1")
    assert usage.published_files == 1
    assert usage.published_bytes == 50
    assert usage.staging_files == 1
    assert usage.staging_bytes == 500
    assert usage.published_bytes + usage.staging_bytes == 550


def test_t_1036_retention_boundary_is_exact(tmp_path: Path) -> None:
    store = _store(tmp_path, retention_ms=7 * DAY_MS)
    now_ms = 1_700_000_000_000
    keep = _save(store, KEY_A, "s_1", "d_1", "keep.bin", b"k")
    boundary = _save(store, KEY_A, "s_1", "d_2", "boundary.bin", b"b")
    older = _save(store, KEY_A, "s_1", "d_3", "older.bin", b"o")
    _age(Path(keep.path), now_ms - 6 * DAY_MS - 23 * 60 * 60 * 1000)
    _age(Path(boundary.path), now_ms - 7 * DAY_MS)
    _age(Path(older.path), now_ms - 7 * DAY_MS - 1000)

    report = store.sweep(now_ms)
    assert report.expired == 2
    assert report.removed == 2
    assert report.truncated is False
    assert Path(keep.path).exists()
    assert not Path(boundary.path).exists()
    assert not Path(older.path).exists()


def test_t_1036_staging_ttl_boundary_is_exact(tmp_path: Path) -> None:
    store = _store(tmp_path, staging_ttl_ms=DAY_MS)
    now_ms = 1_700_000_000_000
    fresh = Path(store.prepare_staging(KEY_A, "s_1", 0))
    stale = Path(store.prepare_staging(KEY_A, "s_1", 1))
    (fresh / "body").write_bytes(b"x")
    (stale / "body").write_bytes(b"y")
    _age(fresh, now_ms - DAY_MS + 1000)
    _age(stale, now_ms - DAY_MS)

    report = store.sweep(now_ms)
    assert report.staging_removed == 1
    assert report.removed == 1
    assert fresh.exists()
    assert not stale.exists()


def test_t_1037_sweep_is_bounded_and_reports_truncation(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = Path(store.temp_path(KEY_A, "s_1", "d_0")).parent
    now_ms = 1_700_000_000_000
    for index in range(1001):
        path = session / f"f{index:04}.bin"
        path.write_bytes(b"x")
        _age(path, now_ms - 30 * DAY_MS)

    first = store.sweep(now_ms)
    assert first.removed == 1000
    assert first.expired == 1000
    assert first.truncated is True
    assert len(list(session.glob("f*.bin"))) == 1

    second = store.sweep(now_ms)
    assert second.removed == 1
    assert second.expired == 1
    assert second.truncated is False
    assert list(session.glob("f*.bin")) == []


def test_t_1038_delete_is_idempotent(tmp_path: Path) -> None:
    store = _store(tmp_path)
    saved = _save(store, KEY_A, "s_1", "d_1", "gone.bin", b"12345")
    first = store.delete(KEY_A, "s_1", "gone.bin")
    assert (first.deleted, first.bytes_freed, first.already_deleted) == (1, 5, False)
    second = store.delete(KEY_A, "s_1", "gone.bin")
    assert (second.deleted, second.bytes_freed, second.already_deleted) == (0, 0, True)
    assert not Path(saved.path).exists()


def test_t_1038_delete_all_is_profile_scoped_and_skips_staging(tmp_path: Path) -> None:
    store = _store(tmp_path)
    a1 = _save(store, KEY_A, "s_1", "d_1", "a1.bin", b"a")
    a2 = _save(store, KEY_A, "s_2", "d_2", "a2.bin", b"bb")
    b1 = _save(store, KEY_B, "s_3", "d_3", "b1.bin", b"bbb")
    epoch = Path(store.prepare_staging(KEY_A, "s_1", 0))
    (epoch / "body").write_bytes(b"s")
    part = Path(store.temp_path(KEY_A, "s_1", "d_part"))
    part.write_bytes(b"p")

    result = store.delete_all(KEY_A)
    assert result.deleted == 2
    assert result.bytes_freed == 3
    assert not Path(a1.path).exists()
    assert not Path(a2.path).exists()
    assert Path(b1.path).exists()
    assert (epoch / "body").exists()
    assert part.exists()
    again = store.delete_all(KEY_A)
    assert again.deleted == 0


def _symlinks_available() -> bool:
    """Platform capability probe: Windows may refuse symlink creation for a user."""
    try:
        with tempfile.TemporaryDirectory() as folder:
            probe = Path(folder) / "probe"
            probe.symlink_to(Path(folder) / "target")
    except (OSError, NotImplementedError):
        return False
    return True


_SYMLINKS = _symlinks_available()


@pytest.mark.skipif(not _SYMLINKS, reason="symlinks are not permitted on this platform")
def test_t_1038_delete_all_skips_a_symlinked_leaf(tmp_path: Path) -> None:
    store = _store(tmp_path)
    saved = _save(store, KEY_A, "s_1", "d_1", "real.bin", b"r")
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"outside")
    link = store.root / KEY_A / "s_1" / "link.bin"
    link.symlink_to(outside)
    result = store.delete_all(KEY_A)
    assert result.deleted == 1
    assert not Path(saved.path).exists()
    assert link.is_symlink()
    assert outside.read_bytes() == b"outside"


def test_t_1041_second_publish_same_target_is_store_level(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first = _save(store, KEY_A, "s_1", "d_1", "same.bin", b"first")
    second = _save(store, KEY_A, "s_1", "d_2", "same.bin", b"second")
    assert second.filename == "same (1).bin"
    assert Path(first.path).read_bytes() == b"first"
    assert Path(second.path).read_bytes() == b"second"

    Path(first.path).unlink()
    third = _save(store, KEY_A, "s_1", "d_3", "same.bin", b"third")
    assert third.filename == "same.bin"
    assert Path(third.path).read_bytes() == b"third"


@pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits are the oracle")
def test_t_1051_posix_leaf_is_0600_and_directory_0700(tmp_path: Path) -> None:
    store = FsDownloadStore(
        tmp_path / "downloads",
        max_bytes=1_000_000,
        max_files=10,
        quota_bytes=10_000_000,
        retention_ms=7 * DAY_MS,
        staging_ttl_ms=DAY_MS,
        secure=default_secure_file(),
    )
    saved = _save(store, KEY_A, "s_1", "d_1", "secret.bin", b"secret")
    path = Path(saved.path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert saved.security.verified is True
    assert saved.security.mode == 0o600


def test_t_1052_readback_failure_removes_the_published_target(tmp_path: Path) -> None:
    store = FsDownloadStore(
        tmp_path / "downloads",
        max_bytes=1_000_000,
        max_files=10,
        quota_bytes=10_000_000,
        retention_ms=7 * DAY_MS,
        staging_ttl_ms=DAY_MS,
        secure=_RejectingAcl(),
    )
    with pytest.raises(PageHandError) as caught:
        _save(store, KEY_A, "s_1", "d_1", "report.bin", b"x")
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    session = store.root / KEY_A / "s_1"
    assert not (session / "report.bin").exists()
    assert list(session.glob(".part-*")) == []


def test_t_1052_protected_dacl_is_accepted(tmp_path: Path) -> None:
    store = FsDownloadStore(
        tmp_path / "downloads",
        max_bytes=1_000_000,
        max_files=10,
        quota_bytes=10_000_000,
        retention_ms=7 * DAY_MS,
        staging_ttl_ms=DAY_MS,
        secure=_AcceptedAcl(),
    )
    saved = _save(store, KEY_A, "s_1", "d_1", "report.bin", b"x")
    assert saved.security.verified is True
    assert any(label.startswith(f"{SYSTEM_SID}:") for label in saved.security.aces)
    assert any(label.startswith(f"{ADMINISTRATORS_SID}:") for label in saved.security.aces)


def test_t_1052_platform_backend_verifies_a_real_leaf(tmp_path: Path) -> None:
    store = _store(tmp_path)
    saved = _save(store, KEY_A, "s_1", "d_1", "real.bin", b"real")
    assert saved.security.verified is True
    assert saved.security.mechanism == ("posix_mode" if os.name == "posix" else "windows_acl")


def test_staging_prepare_and_release_are_private(tmp_path: Path) -> None:
    store = _store(tmp_path)
    epoch = Path(store.prepare_staging(KEY_A, "s_1", 0))
    assert epoch.is_dir()
    assert epoch.parent.parent.name == ".staging"
    (epoch / "body").write_bytes(b"x")
    store.release_staging(KEY_A, "s_1")
    assert not epoch.exists()
    store.release_staging(KEY_A, "s_1")


def test_constructor_rejects_non_positive_caps(tmp_path: Path) -> None:
    for field in ("max_bytes", "max_files", "quota_bytes", "retention_ms", "staging_ttl_ms"):
        with pytest.raises(PageHandError) as caught:
            _store(tmp_path, **{field: 0})
        assert caught.value.code is ErrorCode.CONFIG_INVALID
        assert caught.value.details["field"] == field


def test_candidate_suffix_never_escapes_the_leaf(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for token in ("d_1", "dl-abc", "A" * 64, "0"):
        candidate = candidate_name("report.txt", 101, suffix=token)
        assert Path(candidate).name == candidate
        assert "/" not in candidate and "\\" not in candidate

    for hostile in ("../x", "a/b", "a\\b", "..", "."):
        with pytest.raises(PageHandError) as caught:
            store.temp_path(KEY_A, "s_1", hostile)
        assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID


def test_probe_reports_missing_and_non_regular(tmp_path: Path) -> None:
    store = _store(tmp_path)
    assert store.probe(str(tmp_path / "absent")).exists is False
    directory = tmp_path / "dir"
    directory.mkdir()
    facts = store.probe(str(directory))
    assert (facts.exists, facts.regular, facts.symlink, facts.bytes) == (True, False, False, None)


def test_discard_is_jailed_and_ignores_missing(tmp_path: Path) -> None:
    store = _store(tmp_path)
    saved = _save(store, KEY_A, "s_1", "d_1", "drop.bin", b"x")
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"outside")
    with pytest.raises(PageHandError) as caught:
        store.discard(str(outside))
    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID
    assert outside.exists()
    store.discard(saved.path, str(store.root / KEY_A / "s_1" / "absent"))
    assert not Path(saved.path).exists()


def test_usage_of_an_empty_profile_is_zero(tmp_path: Path) -> None:
    store = _store(tmp_path)
    usage = store.usage(KEY_A, "s_absent")
    assert usage.published_files == 0
    assert usage.published_bytes == 0
    assert usage.staging_files == 0
    assert usage.staging_bytes == 0
    assert store.sweep(1_700_000_000_000).removed == 0
    assert store.delete_all(KEY_B).already_deleted is True


def test_publish_missing_temp_is_named(tmp_path: Path) -> None:
    store = _store(tmp_path)
    missing = store.temp_path(KEY_A, "s_1", "d_missing")
    with pytest.raises(PageHandError) as caught:
        store.publish(missing, KEY_A, "s_1", "x.bin")
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED


def test_publish_rejects_a_symlinked_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(tmp_path)
    temp = Path(store.temp_path(KEY_A, "s_1", "d_1"))
    temp.write_bytes(b"x")
    real = download_publish.lstat_or_none

    def patched(path: Path) -> os.stat_result | None:
        if Path(path) == temp:
            return _symlink_stat()
        return real(path)

    monkeypatch.setattr("pagehand.adapters.fs.download_publish.lstat_or_none", patched)
    with pytest.raises(PageHandError) as caught:
        store.publish(str(temp), KEY_A, "s_1", "x.bin")
    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID


def test_delete_refuses_a_symlinked_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(tmp_path)
    target = store.root / KEY_A / "s_1" / "evil.bin"
    real = download_store.lstat_or_none

    def patched(path: Path) -> os.stat_result | None:
        if Path(path) == target:
            return _symlink_stat()
        return real(path)

    monkeypatch.setattr("pagehand.adapters.fs.downloads.lstat_or_none", patched)
    with pytest.raises(PageHandError) as caught:
        store.delete(KEY_A, "s_1", "evil.bin")
    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID


def test_sweep_removes_stale_part_leaves(tmp_path: Path) -> None:
    store = _store(tmp_path, staging_ttl_ms=DAY_MS)
    now_ms = 1_700_000_000_000
    part = Path(store.temp_path(KEY_A, "s_1", "d_part"))
    part.write_bytes(b"partial")
    _age(part, now_ms - DAY_MS)
    report = store.sweep(now_ms)
    assert report.staging_removed == 1
    assert report.removed == 1
    assert not part.exists()


def test_constructor_rejects_an_empty_root(tmp_path: Path) -> None:
    with pytest.raises(PageHandError) as caught:
        FsDownloadStore(
            Path(" "),
            max_bytes=1,
            max_files=1,
            quota_bytes=1,
            retention_ms=1,
            staging_ttl_ms=1,
        )
    assert caught.value.code is ErrorCode.CONFIG_INVALID


class _RejectingFileAcl(_AcceptedAcl):
    """Directories pass; a temp leaf's own read-back is unproven."""

    def verify(self, path: Path) -> FileSecurity:
        if path.is_dir():
            return self._accepted()
        return FileSecurity(
            mechanism="windows_acl",
            requested=FILE_ALL_ACCESS,
            verified=False,
            mode=None,
            aces=(),
            reason="injected file ACL failure",
        )


class _RejectingDirAcl(_AcceptedAcl):
    """The directory protection is unproven, so staging preparation fails closed."""

    def verify(self, path: Path) -> FileSecurity:
        if path.is_dir():
            return FileSecurity(
                mechanism="windows_acl",
                requested=FILE_ALL_ACCESS,
                verified=False,
                mode=None,
                aces=(),
                reason="injected directory ACL failure",
            )
        return self._accepted()


def _fake_store(tmp_path: Path, secure: object) -> FsDownloadStore:
    return FsDownloadStore(
        tmp_path / "downloads",
        max_bytes=1_000_000,
        max_files=10,
        quota_bytes=10_000_000,
        retention_ms=7 * DAY_MS,
        staging_ttl_ms=DAY_MS,
        secure=secure,
    )


def test_negative_staging_epoch_is_a_config_failure(tmp_path: Path) -> None:
    store = _store(tmp_path)
    with pytest.raises(PageHandError) as caught:
        store.prepare_staging(KEY_A, "s_1", -1)
    assert caught.value.code is ErrorCode.CONFIG_INVALID
    assert caught.value.details["field"] == "epoch"


def test_release_staging_refuses_a_non_directory(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.prepare_staging(KEY_A, "s_1", 0)
    (store.root / KEY_A / ".staging" / "s_9").write_bytes(b"x")
    with pytest.raises(PageHandError) as caught:
        store.release_staging(KEY_A, "s_9")
    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID


def test_discard_of_a_directory_is_named(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.temp_path(KEY_A, "s_1", "d_1")
    with pytest.raises(PageHandError) as caught:
        store.discard(str(store.root))
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED


def test_probe_maps_an_lstat_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(tmp_path)

    def denied(_path: object) -> object:
        raise PermissionError("denied")

    monkeypatch.setattr(download_jail.os, "lstat", denied)
    with pytest.raises(PageHandError) as caught:
        store.probe(str(tmp_path / "x"))
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED


def test_directory_protection_failure_fails_closed(tmp_path: Path) -> None:
    store = _fake_store(tmp_path, _RejectingDirAcl())
    with pytest.raises(PageHandError) as caught:
        store.prepare_staging(KEY_A, "s_1", 0)
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED


def test_temp_protection_failure_removes_the_temp(tmp_path: Path) -> None:
    store = _fake_store(tmp_path, _RejectingFileAcl())
    with pytest.raises(PageHandError) as caught:
        _save(store, KEY_A, "s_1", "d_1", "x.bin", b"x")
    assert caught.value.code is ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED
    session = store.root / KEY_A / "s_1"
    assert list(session.glob(".part-*")) == []
    assert not (session / "x.bin").exists()


def test_mkdir_failure_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(tmp_path)
    real = Path.mkdir

    def denied(self: Path, *args: object, **kwargs: object) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "mkdir", denied)
    with pytest.raises(PageHandError) as caught:
        store.prepare_staging(KEY_A, "s_1", 0)
    monkeypatch.setattr(Path, "mkdir", real)
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED


def test_usage_refuses_a_symlinked_profile_component(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    profile = store.root / KEY_A
    real = download_jail.lstat_or_none

    def patched(path: Path) -> os.stat_result | None:
        if Path(path) == profile:
            return _symlink_stat()
        return real(path)

    monkeypatch.setattr("pagehand.adapters.fs.download_jail.lstat_or_none", patched)
    with pytest.raises(PageHandError) as caught:
        store.usage(KEY_A, "s_1")
    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID


def test_delete_refuses_an_unsafe_leaf_name(tmp_path: Path) -> None:
    store = _store(tmp_path)
    with pytest.raises(PageHandError) as caught:
        store.delete(KEY_A, "s_1", "../escape.bin")
    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID


def test_collision_candidate_is_revalidated_before_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    _save(store, KEY_A, "s_1", "d_1", "safe.bin", b"one")
    monkeypatch.setattr(
        "pagehand.adapters.fs.download_publish.candidate_name", lambda *a, **k: "../escape"
    )
    with pytest.raises(PageHandError) as caught:
        _save(store, KEY_A, "s_1", "d_2", "safe.bin", b"two")
    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID


def test_collision_suffix_falls_back_to_a_stable_hash() -> None:
    from pagehand.adapters.fs.download_publish import _suffix_token

    assert _suffix_token(Path(".part-d_7")) == "d_7"
    expected = hashlib.sha256(b"plain.tmp").hexdigest()[:16]
    assert _suffix_token(Path("plain.tmp")) == expected


def test_hash_open_failure_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(tmp_path)
    real = Path.open

    def denied(self: Path, mode: str = "r", *args: object, **kwargs: object) -> object:
        if mode == "rb":
            raise PermissionError("denied")
        return real(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", denied)
    with pytest.raises(PageHandError) as caught:
        _save(store, KEY_A, "s_1", "d_1", "x.bin", b"x")
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED


def test_sweep_refuses_a_non_directory_root(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.root.parent.mkdir(parents=True, exist_ok=True)
    store.root.write_bytes(b"not a jail")
    with pytest.raises(PageHandError) as caught:
        store.sweep(1_700_000_000_000)
    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID


def test_usage_is_bounded_by_twice_max_files(tmp_path: Path) -> None:
    store = _store(tmp_path, max_files=1)
    for index in range(3):
        _save(store, KEY_A, "s_1", f"d_{index}", "same.bin", b"x")
    assert len(list((store.root / KEY_A / "s_1").glob("same*"))) == 3
    usage = store.usage(KEY_A, "s_1")
    assert usage.published_files == 2


def test_delete_all_is_bounded_and_a_second_pass_finishes(tmp_path: Path) -> None:
    store = _store(tmp_path, max_files=1)
    _save(store, KEY_A, "s_1", "d_1", "one.bin", b"1")
    _save(store, KEY_A, "s_1", "d_2", "two.bin", b"2")
    first = store.delete_all(KEY_A)
    assert first.deleted == 1
    assert first.truncated is True
    assert first.remaining == 1
    second = store.delete_all(KEY_A)
    assert second.deleted == 1
    assert second.truncated is False
    assert second.remaining is None
    assert list((store.root / KEY_A / "s_1").glob("*.bin")) == []


def test_sweep_keeps_a_fresh_part_and_a_hidden_leaf(tmp_path: Path) -> None:
    store = _store(tmp_path, staging_ttl_ms=DAY_MS)
    now_ms = 1_700_000_000_000
    part = Path(store.temp_path(KEY_A, "s_1", "d_part"))
    part.write_bytes(b"fresh")
    hidden = store.root / KEY_A / "s_1" / ".hidden"
    hidden.write_bytes(b"hidden")
    _age(part, now_ms)
    _age(hidden, now_ms)
    report = store.sweep(now_ms)
    assert report.removed == 0
    assert part.exists()
    assert hidden.exists()


def test_sweep_skips_non_directory_entries(tmp_path: Path) -> None:
    store = _store(tmp_path)
    session = Path(store.temp_path(KEY_A, "s_1", "d_1")).parent
    (store.root / "junk").write_bytes(b"junk")
    (store.root / KEY_A / "junk").write_bytes(b"junk")
    report = store.sweep(1_700_000_000_000)
    assert report.removed == 0
    assert (store.root / "junk").exists()
    assert (store.root / KEY_A / "junk").exists()
    assert session.is_dir()


def test_sweep_maps_an_unlink_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(tmp_path, staging_ttl_ms=DAY_MS)
    now_ms = 1_700_000_000_000
    part = Path(store.temp_path(KEY_A, "s_1", "d_part"))
    part.write_bytes(b"partial")
    _age(part, now_ms - DAY_MS)
    real = Path.unlink

    def denied(self: Path, *args: object, **kwargs: object) -> None:
        if self.name.startswith(".part-"):
            raise PermissionError("denied")
        real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", denied)
    with pytest.raises(PageHandError) as caught:
        store.sweep(now_ms)
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED


def test_sweep_maps_an_rmtree_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(tmp_path, staging_ttl_ms=DAY_MS)
    now_ms = 1_700_000_000_000
    epoch = Path(store.prepare_staging(KEY_A, "s_1", 0))
    _age(epoch, now_ms - DAY_MS)

    def denied(_path: object) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr("pagehand.adapters.fs.download_scan.shutil.rmtree", denied)
    with pytest.raises(PageHandError) as caught:
        store.sweep(now_ms)
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED


def test_usage_maps_a_scandir_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(tmp_path)
    store.temp_path(KEY_A, "s_1", "d_1")

    def denied(_path: object) -> object:
        raise PermissionError("denied")

    monkeypatch.setattr("pagehand.adapters.fs.download_scan.os.scandir", denied)
    with pytest.raises(PageHandError) as caught:
        store.usage(KEY_A, "s_1")
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED


def test_release_staging_maps_an_rmtree_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    store.prepare_staging(KEY_A, "s_1", 0)

    def denied(_path: object) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr("pagehand.adapters.fs.downloads.shutil.rmtree", denied)
    with pytest.raises(PageHandError) as caught:
        store.release_staging(KEY_A, "s_1")
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED


def test_delete_maps_an_unlink_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(tmp_path)
    _save(store, KEY_A, "s_1", "d_1", "x.bin", b"x")
    real = Path.unlink

    def denied(self: Path, *args: object, **kwargs: object) -> None:
        if self.name == "x.bin":
            raise PermissionError("denied")
        real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", denied)
    with pytest.raises(PageHandError) as caught:
        store.delete(KEY_A, "s_1", "x.bin")
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED


def test_constructor_maps_a_resolve_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(self: Path, *args: object, **kwargs: object) -> Path:
        raise OSError("denied")

    monkeypatch.setattr(Path, "resolve", denied)
    with pytest.raises(PageHandError) as caught:
        FsDownloadStore(
            Path("downloads"),
            max_bytes=1,
            max_files=1,
            quota_bytes=1,
            retention_ms=1,
            staging_ttl_ms=1,
        )
    assert caught.value.code is ErrorCode.CONFIG_INVALID


def test_collision_candidate_non_regular_is_refused(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _save(store, KEY_A, "s_1", "d_1", "safe.bin", b"one")
    (store.root / KEY_A / "s_1" / "safe (1).bin").mkdir()
    with pytest.raises(PageHandError) as caught:
        _save(store, KEY_A, "s_1", "d_2", "safe.bin", b"two")
    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID


def test_publish_detects_a_vanished_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(tmp_path)

    def vanished(path: Path, _max_bytes: int) -> tuple[int, str]:
        path.unlink()
        return 0, hashlib.sha256(b"").hexdigest()

    monkeypatch.setattr("pagehand.adapters.fs.download_publish.hash_file", vanished)
    with pytest.raises(PageHandError) as caught:
        _save(store, KEY_A, "s_1", "d_1", "x.bin", b"x")
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED


def test_publish_detects_a_size_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(tmp_path)
    monkeypatch.setattr(
        "pagehand.adapters.fs.download_publish.hash_file",
        lambda _path, _max_bytes: (999, hashlib.sha256(b"x").hexdigest()),
    )
    with pytest.raises(PageHandError) as caught:
        _save(store, KEY_A, "s_1", "d_1", "x.bin", b"x")
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED
    assert not (store.root / KEY_A / "s_1" / "x.bin").exists()


def _make_junction(link: Path, target: Path) -> bool:
    """Create a real Windows junction when the host permits it (no admin needed)."""
    if os.name != "nt":
        return False
    target.mkdir(parents=True, exist_ok=True)
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv, tmp paths only
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            check=False,
        )
    except OSError:
        return False
    probe = getattr(os.path, "isjunction", None)
    return done.returncode == 0 and probe is not None and bool(probe(link))


def test_t_1057_a_junction_session_dir_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A junction parent is a jail escape even though S_ISLNK does not name it."""
    store = _store(tmp_path)
    session_dir = store.root / KEY_A / "s_j"
    outside = tmp_path / "outside"
    created = _make_junction(session_dir, outside)
    if not created:
        session_dir.mkdir(parents=True)
        monkeypatch.setattr(download_links, "is_junction", lambda path: Path(path) == session_dir)
    try:
        with pytest.raises(PageHandError) as caught:
            store.temp_path(KEY_A, "s_j", "d_1")
        assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID
    finally:
        if created:
            session_dir.rmdir()
