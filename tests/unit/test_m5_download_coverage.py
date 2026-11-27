"""M5-DOWNLOADS defensive branches — the jail/scan/name owners at 100% line+branch.

The scenario tests (`test_m5_download_store.py`, `test_m5_download_name.py`) prove
behaviour through the public store. These focused tests cover the remaining
branches: a vanished directory, a raising ``DirEntry.stat``, a symlink/non-file in
a walk, truncated delete/sweep passes, and the two re-validation guards that must
hold even if a helper regresses. Each assertion is an observable fact (a returned
value, a count read back, or a named error), never an existence check.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from pagehand.adapters.fs import download_jail, download_links, download_publish, download_scan
from pagehand.adapters.fs import downloads as download_store
from pagehand.domain import download_name
from pagehand.domain.errors import ErrorCode, PageHandError

DAY_MS = 24 * 60 * 60 * 1000


class _Entry:
    """A minimal ``os.DirEntry`` double: only the attributes the walkers read."""

    def __init__(
        self,
        name: str,
        *,
        path: str | None = None,
        symlink: bool = False,
        directory: bool = False,
        file: bool = True,
        size: int = 10,
        mtime: float = 0.0,
        stat_exc: OSError | None = None,
    ) -> None:
        self.name = name
        self.path = path or name
        self._symlink = symlink
        self._directory = directory
        self._file = file
        self._size = size
        self._mtime = mtime
        self._stat_exc = stat_exc

    def is_symlink(self) -> bool:
        return self._symlink

    def is_dir(self, follow_symlinks: bool = True) -> bool:
        return self._directory

    def is_file(self, follow_symlinks: bool = True) -> bool:
        return self._file

    def stat(self, follow_symlinks: bool = True) -> os.stat_result:
        if self._stat_exc is not None:
            raise self._stat_exc
        return SimpleNamespace(st_size=self._size, st_mtime=self._mtime)  # type: ignore[return-value]


def _fake_scandir(monkeypatch: pytest.MonkeyPatch, mapping: dict[str, list[_Entry]]) -> None:
    monkeypatch.setattr(download_scan, "_scandir", lambda path: iter(mapping.get(str(path), [])))


# --- _scandir / _entry_size / _entry_mtime_ms --------------------------------


def test_scandir_missing_directory_is_an_empty_scan(tmp_path: Path) -> None:
    assert list(download_scan._scandir(tmp_path / "absent")) == []  # noqa: SLF001


def test_scandir_oserror_is_a_named_save_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(path: Path) -> object:
        raise PermissionError("denied")

    monkeypatch.setattr(download_scan.os, "scandir", denied)
    with pytest.raises(PageHandError) as caught:
        list(download_scan._scandir(tmp_path))  # noqa: SLF001
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED


def test_entry_size_vanished_and_oserror(tmp_path: Path) -> None:
    assert download_scan._entry_size(_Entry("a", stat_exc=FileNotFoundError())) is None  # noqa: SLF001
    with pytest.raises(PageHandError) as caught:
        download_scan._entry_size(_Entry("b", stat_exc=PermissionError("denied")))  # noqa: SLF001
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED
    assert caught.value.details["action"] == "usage"


def test_entry_mtime_vanished_and_oserror() -> None:
    assert download_scan._entry_mtime_ms(_Entry("a", stat_exc=FileNotFoundError())) is None  # noqa: SLF001
    with pytest.raises(PageHandError) as caught:
        download_scan._entry_mtime_ms(_Entry("b", stat_exc=PermissionError("denied")))  # noqa: SLF001
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED
    assert caught.value.details["action"] == "sweep"


# --- _walk_files -------------------------------------------------------------


def test_walk_files_skips_symlink_non_file_and_vanished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "staging"
    sub = root / "sub"
    _fake_scandir(
        monkeypatch,
        {
            str(root): [
                _Entry("link", path=str(root / "link"), symlink=True),
                _Entry("sub", path=str(sub), directory=True, file=False),
                _Entry("socket", path=str(root / "socket"), file=False),
                _Entry("gone", path=str(root / "gone"), stat_exc=FileNotFoundError()),
                _Entry("keep.bin", path=str(root / "keep.bin"), size=7),
            ],
            str(sub): [_Entry("nested.bin", path=str(sub / "nested.bin"), size=3)],
        },
    )
    found = {path.name: size for path, size in download_scan._walk_files(root, 50)}  # noqa: SLF001
    assert found == {"keep.bin": 7, "nested.bin": 3}


def test_walk_files_stops_at_the_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "staging"
    _fake_scandir(
        monkeypatch,
        {
            str(root): [
                _Entry("one.bin", path=str(root / "one.bin")),
                _Entry("two.bin", path=str(root / "two.bin")),
            ]
        },
    )
    found = list(download_scan._walk_files(root, 1))  # noqa: SLF001
    assert [path.name for path, _size in found] == ["one.bin"]


# --- scan_usage --------------------------------------------------------------


def test_scan_usage_skips_non_file_symlink_hidden_and_vanished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = tmp_path / "p"
    session = profile / "s_1"
    session.mkdir(parents=True)
    _fake_scandir(
        monkeypatch,
        {
            str(session): [
                _Entry("nested", directory=True, file=False),
                _Entry("link", symlink=True),
                _Entry("gone", stat_exc=FileNotFoundError()),
                _Entry(".hidden", size=99),
                _Entry(".part-d1", size=5),
                _Entry("published.bin", size=11),
            ]
        },
    )
    usage = download_scan.scan_usage(profile, session, 50)
    assert (usage.published_files, usage.published_bytes) == (1, 11)
    assert (usage.staging_files, usage.staging_bytes) == (1, 5)


# --- delete_profile_files ----------------------------------------------------


def test_delete_profile_missing_is_idempotent(tmp_path: Path) -> None:
    result = download_scan.delete_profile_files(tmp_path / "absent", 10)
    assert (result.deleted, result.bytes_freed, result.already_deleted) == (0, 0, True)


def test_delete_profile_skips_files_hidden_dirs_and_hidden_children(tmp_path: Path) -> None:
    profile = tmp_path / "p"
    session = profile / "s_1"
    session.mkdir(parents=True)
    (profile / "loose.txt").write_bytes(b"x")
    hidden = profile / ".staging"
    hidden.mkdir()
    (hidden / "secret.bin").write_bytes(b"y")
    (session / ".keep").write_bytes(b"z")
    published = session / "pub.bin"
    published.write_bytes(b"12345")
    result = download_scan.delete_profile_files(profile, 10)
    assert (result.deleted, result.bytes_freed) == (1, 5)
    assert not published.exists()
    assert (session / ".keep").exists() and (hidden / "secret.bin").exists()


def test_delete_profile_skips_child_symlink_and_vanished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = tmp_path / "p"
    session = profile / "s_1"
    session.mkdir(parents=True)
    (session / "keep.bin").write_bytes(b"abc")
    _fake_scandir(
        monkeypatch,
        {
            str(profile): [_Entry("s_1", path=str(session), directory=True, file=False)],
            str(session): [
                _Entry("link", path=str(session / "link"), symlink=True),
                _Entry("gone", path=str(session / "gone"), stat_exc=FileNotFoundError()),
                _Entry("keep.bin", path=str(session / "keep.bin"), size=3),
            ],
        },
    )
    result = download_scan.delete_profile_files(profile, 10)
    assert (result.deleted, result.bytes_freed) == (1, 3)
    assert not (session / "keep.bin").exists()


def test_delete_profile_stops_at_the_limit(tmp_path: Path) -> None:
    profile = tmp_path / "p"
    for name in ("s_1", "s_2"):
        session = profile / name
        session.mkdir(parents=True)
        (session / f"{name}.bin").write_bytes(b"abc")
    result = download_scan.delete_profile_files(profile, 1)
    assert result.deleted == 1
    assert result.already_deleted is False


# --- _unlink / _remove_tree --------------------------------------------------


def test_unlink_and_remove_tree_missing_are_false(tmp_path: Path) -> None:
    assert download_scan._unlink(tmp_path / "absent") is False  # noqa: SLF001
    assert download_scan._remove_tree(tmp_path / "absent") is False  # noqa: SLF001


# --- _sweep_staging ----------------------------------------------------------


def _age(path: Path, now_ms: int) -> None:
    seconds = now_ms // 1000
    os.utime(path, (seconds, seconds))


def test_sweep_staging_skips_non_dirs_and_fresh_epoch(tmp_path: Path) -> None:
    profile = tmp_path / "p"
    staging = profile / ".staging" / "s_1"
    staging.mkdir(parents=True)
    (profile / ".staging" / "loose.txt").write_bytes(b"x")
    (staging / "loose.txt").write_bytes(b"y")
    epoch = staging / "e1"
    epoch.mkdir()
    tally = download_scan._Tally(limit=10)  # noqa: SLF001
    download_scan._sweep_staging(profile, 1_000_000, DAY_MS, tally)  # noqa: SLF001
    assert tally.report().removed == 0
    assert epoch.exists()


def test_sweep_staging_truncates_before_work(tmp_path: Path) -> None:
    staging = tmp_path / "p" / ".staging" / "s_1"
    epoch = staging / "e1"
    epoch.mkdir(parents=True)
    tally = download_scan._Tally(limit=0)  # noqa: SLF001
    download_scan._sweep_staging(tmp_path / "p", 1_000_000, DAY_MS, tally)  # noqa: SLF001
    assert tally.report().truncated is True
    assert epoch.exists()


def test_sweep_staging_remove_tree_false_skips_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staging = tmp_path / "p" / ".staging" / "s_1"
    epoch = staging / "e1"
    epoch.mkdir(parents=True)
    _age(epoch, 0)
    monkeypatch.setattr(download_scan, "_remove_tree", lambda path: False)
    tally = download_scan._Tally(limit=10)  # noqa: SLF001
    download_scan._sweep_staging(tmp_path / "p", 10 * DAY_MS, DAY_MS, tally)  # noqa: SLF001
    assert (tally.report().removed, tally.report().staging_removed) == (0, 0)


# --- _sweep_session ----------------------------------------------------------


def test_sweep_session_skips_non_file(tmp_path: Path) -> None:
    session = tmp_path / "s"
    (session / "nested").mkdir(parents=True)
    (session / "fresh.bin").write_bytes(b"x")
    tally = download_scan._Tally(limit=10)  # noqa: SLF001
    download_scan._sweep_session(session, 1_000, DAY_MS, DAY_MS, tally)  # noqa: SLF001
    assert tally.report().removed == 0


def test_sweep_session_unlink_false_keeps_counts_at_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = tmp_path / "s"
    session.mkdir()
    part = session / ".part-d1"
    old = session / "old.bin"
    part.write_bytes(b"x")
    old.write_bytes(b"y")
    _age(part, 0)
    _age(old, 0)
    monkeypatch.setattr(download_scan, "_unlink", lambda path: False)
    tally = download_scan._Tally(limit=10)  # noqa: SLF001
    download_scan._sweep_session(session, 10 * DAY_MS, DAY_MS, DAY_MS, tally)  # noqa: SLF001
    assert (tally.report().removed, tally.report().expired) == (0, 0)


# --- sweep_tree --------------------------------------------------------------


def test_sweep_tree_skips_hidden_and_non_dir_profiles(tmp_path: Path) -> None:
    root = tmp_path / "downloads"
    root.mkdir()
    (root / "loose.txt").write_bytes(b"x")
    (root / ".hidden").mkdir()
    report = download_scan.sweep_tree(
        root, 10 * DAY_MS, retention_ms=DAY_MS, staging_ttl_ms=DAY_MS, limit=10
    )
    assert report.removed == 0


def test_sweep_tree_breaks_when_staging_is_truncated(tmp_path: Path) -> None:
    root = tmp_path / "downloads"
    staging = root / "p" / ".staging" / "s_1"
    for name in ("e1", "e2"):
        epoch = staging / name
        epoch.mkdir(parents=True)
        _age(epoch, 0)
    report = download_scan.sweep_tree(
        root, 10 * DAY_MS, retention_ms=DAY_MS, staging_ttl_ms=DAY_MS, limit=1
    )
    assert report.truncated is True
    assert report.staging_removed == 1


# --- download_jail -----------------------------------------------------------


def test_save_failed_without_a_path_omits_it() -> None:
    bare = download_jail.save_failed("scan", FileNotFoundError("gone"))
    assert "path" not in bare.details
    named = download_jail.save_failed("scan", FileNotFoundError("gone"), path="/jail/x")
    assert named.details["path"] == "/jail/x"


def test_publishable_revalidates_a_regressed_sanitizer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(download_jail, "sanitize_download_name", lambda *a, **k: "../escape")
    with pytest.raises(PageHandError) as caught:
        download_jail.publishable("safe.bin")
    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID
    assert caught.value.details["reason"] == "parent_traversal"


def test_guard_under_refuses_an_outside_target(tmp_path: Path) -> None:
    root = tmp_path / "jail"
    with pytest.raises(PageHandError) as caught:
        download_jail.guard_under(root, tmp_path / "other")
    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID
    assert caught.value.details["reason"] == "outside_root"


def test_make_dir_that_vanishes_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(download_jail, "lstat_or_none", lambda path: None)
    with pytest.raises(PageHandError) as caught:
        download_jail._make_dir(tmp_path / "created")  # noqa: SLF001
    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED
    assert caught.value.details["action"] == "prepare_staging"


def test_inside_root_resolve_error_is_false(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "jail"

    def denied(self: Path) -> Path:
        raise OSError("cannot resolve")

    monkeypatch.setattr(Path, "resolve", denied)
    assert download_jail.inside_root(root, root / "profile" / "leaf.bin") is False


def test_quiet_discard_swallows_an_unlink_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "unlink", denied)
    download_jail.quiet_discard(tmp_path / "leaf", None)


# --- download_publish --------------------------------------------------------


def test_suffix_token_falls_back_to_a_hash() -> None:
    from pagehand.adapters.fs.download_publish import _suffix_token

    assert _suffix_token(Path(".part-")) != ""
    assert _suffix_token(Path(".part-a.b")) == _suffix_token(Path("x/.part-a.b"))


def test_collision_exhaustion_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session_dir = tmp_path / "session"
    session_dir.mkdir()
    (session_dir / "taken.bin").write_bytes(b"x")
    monkeypatch.setattr(download_publish, "_candidate", lambda safe, attempt, suffix: "taken.bin")
    with pytest.raises(PageHandError) as caught:
        download_publish._choose_target(session_dir, "taken.bin", False, "suffix")  # noqa: SLF001
    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID
    assert caught.value.details["reason"] == "collision_exhausted"


def test_collision_fallback_uses_the_next_free_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_dir = tmp_path / "session"
    session_dir.mkdir()
    (session_dir / "taken.bin").write_bytes(b"x")

    def candidate(safe: str, attempt: int, suffix: str) -> str:
        return "taken.bin" if attempt <= download_publish.MAX_COLLISION_ATTEMPTS else "free.bin"

    monkeypatch.setattr(download_publish, "_candidate", candidate)
    target = download_publish._choose_target(session_dir, "taken.bin", False, "suffix")  # noqa: SLF001
    assert target.name == "free.bin"
    assert not target.exists()


# --- FsDownloadStore delete/release -----------------------------------------


def _store(tmp_path: Path) -> download_store.FsDownloadStore:
    from pagehand.adapters.fs.secure_file import default_secure_file

    return download_store.FsDownloadStore(
        tmp_path / "downloads",
        max_bytes=1_000,
        max_files=10,
        quota_bytes=10_000,
        retention_ms=DAY_MS,
        staging_ttl_ms=DAY_MS,
        secure=default_secure_file(),
    )


def test_release_staging_vanished_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    target = store.root / download_name.profile_key("p") / ".staging" / "s_1"
    target.mkdir(parents=True)

    def denied(path: Path) -> None:
        raise FileNotFoundError("gone")

    monkeypatch.setattr(download_store.shutil, "rmtree", denied)
    store.release_staging(download_name.profile_key("p"), "s_1")


def test_delete_outside_session_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(tmp_path)
    monkeypatch.setattr(download_store, "leaf", lambda name: "../escape.bin")
    with pytest.raises(PageHandError) as caught:
        store.delete(download_name.profile_key("p"), "s_1", "safe.bin")
    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID
    assert caught.value.details["reason"] == "outside_session"


def test_delete_vanished_after_probe_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    key = download_name.profile_key("p")
    session = store.root / key / "s_1"
    session.mkdir(parents=True)
    (session / "gone.bin").write_bytes(b"x")

    def denied(self: Path) -> None:
        raise FileNotFoundError("gone")

    monkeypatch.setattr(Path, "unlink", denied)
    result = store.delete(key, "s_1", "gone.bin")
    assert (result.deleted, result.bytes_freed, result.already_deleted) == (0, 0, True)


# --- download_name -----------------------------------------------------------


def test_truncate_leaf_with_an_empty_stem_drops_the_dot() -> None:
    assert download_name._truncate_leaf(".gz") == "gz"  # noqa: SLF001


def test_caller_name_over_255_bytes_is_refused() -> None:
    name = "я" * 130
    assert len(name) <= download_name.MAX_LEAF_CHARS
    assert len(name.encode("utf-8")) > download_name.MAX_LEAF_BYTES
    assert download_name.caller_name_problem(name) == "too_many_bytes"


# --- P3 Windows reparse/junction oracle -------------------------------------


def test_a_reparse_point_is_refused_and_probed_as_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path.resolve()
    target = root / "p" / "s"
    fake = SimpleNamespace(
        st_mode=stat.S_IFDIR | 0o700,
        st_file_attributes=download_jail.FILE_ATTRIBUTE_REPARSE_POINT,
    )
    monkeypatch.setattr(
        download_jail, "lstat_or_none", lambda path: fake if path == target else None
    )
    with pytest.raises(PageHandError) as caught:
        download_jail.guard_chain(root, target)
    assert caught.value.code is ErrorCode.DOWNLOAD_PATH_INVALID
    probe = download_jail.probe_path(target)
    assert probe.symlink is True and probe.regular is False and probe.exists is True


def test_the_junction_probe_is_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(download_jail.os.path, "isjunction", None)
    assert download_jail.is_junction(Path("x")) is False

    def denied(_path: object) -> bool:
        raise OSError("the junction attribute is unreadable")

    monkeypatch.setattr(download_jail.os.path, "isjunction", denied)
    assert download_jail.is_junction(Path("x")) is True


def test_a_junction_directory_entry_is_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tmp_path / "real"
    real.mkdir()
    junction = _Entry("junction", path=str(tmp_path / "junction"), directory=True, file=False)
    monkeypatch.setattr(download_links, "is_junction", lambda path: str(path) == junction.path)
    assert download_jail.entry_is_link(junction) is True
    assert download_jail.entry_is_link(_Entry("file", path=str(real), file=True)) is False
    assert download_jail.entry_is_link(_Entry("link", symlink=True)) is True


def test_count_remaining_skips_non_published_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = tmp_path / "p"
    session = profile / "s_1"
    keep = session / "keep.bin"
    keep.parent.mkdir(parents=True)
    keep.write_bytes(b"x")
    hidden_dir = profile / ".hidden"
    hidden_dir.mkdir()
    _fake_scandir(
        monkeypatch,
        {
            str(profile): [
                _Entry(".hidden", path=str(hidden_dir), directory=True, file=False),
                _Entry("loose.txt", path=str(profile / "loose.txt")),
                _Entry(
                    "link", path=str(profile / "link"), symlink=True, directory=True, file=False
                ),
                _Entry("s_1", path=str(session), directory=True, file=False),
            ],
            str(session): [
                _Entry("keep.bin", path=str(keep), size=1),
                _Entry(".keep", path=str(session / ".keep"), size=1),
                _Entry("linkchild", path=str(session / "linkchild"), symlink=True, file=False),
                _Entry("dirchild", path=str(session / "dirchild"), directory=True, file=False),
            ],
        },
    )
    assert download_scan._count_remaining(profile) == 1  # noqa: SLF001
