"""Download-jail scans — usage, delete and the bounded retention sweep.

Usage is recounted from disk (ARCH-DOWNLOADS §6.2); an out-of-band delete cannot
make the quota lie. Walks are bounded, symlink-free and counting-disjoint.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from pagehand.adapters.fs.download_jail import (
    PART_PREFIX,
    entry_is_link,
    is_directory,
    is_link_path,
    lstat_or_none,
    path_invalid,
    save_failed,
)
from pagehand.ports.downloads import DeletedDownload, DownloadUsage, SweepReport

SWEEP_LIMIT = 1000


def _scandir(path: Path) -> Iterator[os.DirEntry[str]]:
    """Directory entries; a vanished dir ends the scan, other errors are named."""
    try:
        with os.scandir(path) as entries:
            yield from entries
    except FileNotFoundError:
        return
    except OSError as exc:
        raise save_failed("scan", exc, path=str(path)) from exc


def _entry_size(entry: os.DirEntry[str]) -> int | None:
    try:
        return entry.stat(follow_symlinks=False).st_size
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise save_failed("usage", exc, path=entry.path) from exc


def _entry_mtime_ms(entry: os.DirEntry[str]) -> int | None:
    try:
        return int(entry.stat(follow_symlinks=False).st_mtime * 1000)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise save_failed("sweep", exc, path=entry.path) from exc


def _walk_files(path: Path, limit: int) -> Iterator[tuple[Path, int]]:
    """Recursive regular files under ``path``; symlinks are skipped, not followed."""
    stack = [path]
    seen = 0
    while stack:
        current = stack.pop()
        for entry in _scandir(current):
            if seen >= limit:
                return
            seen += 1
            if entry_is_link(entry):
                continue
            if entry.is_dir(follow_symlinks=False):
                stack.append(Path(entry.path))
                continue
            if not entry.is_file(follow_symlinks=False):
                continue
            size = _entry_size(entry)
            if size is not None:
                yield Path(entry.path), size


def _require_real_dir(path: Path) -> bool:
    """True when the path is an existing real directory; a link/junction is a refusal."""
    info = lstat_or_none(path)
    if info is None:
        return False
    if is_link_path(path, info) or not is_directory(info):
        raise path_invalid("path", "not_a_directory")
    return True


def _published_leaves(profile: Path) -> Iterator[os.DirEntry[str]]:
    """Regular published leaves under one profile (staging/part/links skipped)."""
    for entry in _scandir(profile):
        if entry_is_link(entry) or not entry.is_dir(follow_symlinks=False):
            continue
        if entry.name.startswith("."):
            continue
        for child in _scandir(Path(entry.path)):
            if entry_is_link(child) or not child.is_file(follow_symlinks=False):
                continue
            if not child.name.startswith("."):
                yield child


def scan_usage(profile: Path, session: Path, limit: int) -> DownloadUsage:
    """Published and staging are counted separately; ``.part`` is staging, never published."""
    published_files = 0
    published_bytes = 0
    staging_files = 0
    staging_bytes = 0
    if _require_real_dir(session):
        seen = 0
        for entry in _scandir(session):
            if seen >= limit:
                break
            seen += 1
            if entry_is_link(entry) or not entry.is_file(follow_symlinks=False):
                continue
            size = _entry_size(entry)
            if size is None:
                continue
            if entry.name.startswith(PART_PREFIX):
                staging_files += 1
                staging_bytes += size
            elif not entry.name.startswith("."):
                published_files += 1
                published_bytes += size
    staging_root = profile / ".staging"
    if _require_real_dir(staging_root):
        for _path, size in _walk_files(staging_root, limit):
            staging_files += 1
            staging_bytes += size
    return DownloadUsage(published_files, published_bytes, staging_files, staging_bytes)


def delete_profile_files(profile: Path, limit: int) -> DeletedDownload:
    """Remove this profile's published leaves only; staging/part/links are skipped.

    A ``max_files`` bound sets ``truncated`` with the exact ``remaining`` count so
    a caller can finish with a second call.
    """
    if not _require_real_dir(profile):
        return DeletedDownload(0, 0, already_deleted=True)
    deleted = 0
    bytes_freed = 0
    seen = 0
    for child in _published_leaves(profile):
        if seen >= limit:
            return DeletedDownload(
                deleted, bytes_freed, deleted == 0, True, _count_remaining(profile)
            )
        seen += 1
        size = _entry_size(child)
        if size is None:
            continue
        _unlink(Path(child.path))
        deleted += 1
        bytes_freed += size
    return DeletedDownload(deleted, bytes_freed, deleted == 0)


def _count_remaining(profile: Path) -> int:
    """Published leaves the truncated pass did not visit (same filters as delete)."""
    return sum(1 for _ in _published_leaves(profile))


@dataclass(slots=True)
class _Tally:
    limit: int
    seen: int = 0
    removed: int = 0
    expired: int = 0
    staging_removed: int = 0
    truncated: bool = False

    def take(self) -> bool:
        """Reserve one candidate slot; ``False`` means the pass is truncated."""
        if self.seen >= self.limit:
            self.truncated = True
            return False
        self.seen += 1
        return True

    def report(self) -> SweepReport:
        return SweepReport(self.removed, self.expired, self.staging_removed, self.truncated)


def _unlink(path: Path) -> bool:
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise save_failed("sweep", exc, path=str(path)) from exc
    return True


def _remove_tree(path: Path) -> bool:
    try:
        shutil.rmtree(path)
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise save_failed("sweep", exc, path=str(path)) from exc
    return True


def _stale(modified_ms: int | None, now_ms: int, ttl_ms: int) -> bool:
    return modified_ms is not None and modified_ms <= now_ms - ttl_ms


def _sweep_staging(profile: Path, now_ms: int, ttl_ms: int, tally: _Tally) -> None:
    staging_root = profile / ".staging"
    if not _require_real_dir(staging_root):
        return
    for session_entry in _scandir(staging_root):
        if entry_is_link(session_entry) or not session_entry.is_dir(follow_symlinks=False):
            continue
        for epoch_entry in _scandir(Path(session_entry.path)):
            if entry_is_link(epoch_entry) or not epoch_entry.is_dir(follow_symlinks=False):
                continue
            if not tally.take():
                return
            if not _stale(_entry_mtime_ms(epoch_entry), now_ms, ttl_ms):
                continue
            if _remove_tree(Path(epoch_entry.path)):
                tally.staging_removed += 1
                tally.removed += 1


def _sweep_session(
    session: Path,
    now_ms: int,
    retention_ms: int,
    staging_ttl_ms: int,
    tally: _Tally,
) -> None:
    for entry in _scandir(session):
        if entry_is_link(entry) or not entry.is_file(follow_symlinks=False):
            continue
        if not tally.take():
            return
        modified_ms = _entry_mtime_ms(entry)
        if entry.name.startswith(PART_PREFIX):
            if not _stale(modified_ms, now_ms, staging_ttl_ms):
                continue
            if _unlink(Path(entry.path)):
                tally.staging_removed += 1
                tally.removed += 1
            continue
        if entry.name.startswith("."):
            continue
        if not _stale(modified_ms, now_ms, retention_ms):
            continue
        if _unlink(Path(entry.path)):
            tally.expired += 1
            tally.removed += 1


def sweep_tree(
    root: Path,
    now_ms: int,
    *,
    retention_ms: int,
    staging_ttl_ms: int,
    limit: int = SWEEP_LIMIT,
) -> SweepReport:
    """One bounded pass: TTL for staging, retention for published files, no follow."""
    tally = _Tally(limit=limit)
    if not _require_real_dir(root):
        return tally.report()
    for profile_entry in _scandir(root):
        if entry_is_link(profile_entry) or profile_entry.name.startswith("."):
            continue
        if not profile_entry.is_dir(follow_symlinks=False):
            continue
        profile = Path(profile_entry.path)
        _sweep_staging(profile, now_ms, staging_ttl_ms, tally)
        if tally.truncated:
            break
        for session_entry in _scandir(profile):
            if entry_is_link(session_entry) or session_entry.name.startswith("."):
                continue
            if not session_entry.is_dir(follow_symlinks=False):
                continue
            _sweep_session(
                Path(session_entry.path),
                now_ms,
                retention_ms,
                staging_ttl_ms,
                tally,
            )
            if tally.truncated:
                break
        if tally.truncated:
            break
    return tally.report()


__all__ = ["SWEEP_LIMIT", "delete_profile_files", "scan_usage", "sweep_tree"]
