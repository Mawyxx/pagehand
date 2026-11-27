"""Filesystem download jail — the only writer of published download bytes.

``FsDownloadStore`` publishes a temp leaf inside ``<root>/<profile_key>/<session_id>``
through the one ``SecureFile`` owner (ADR 0070); the atomic sequence lives in
``download_publish`` and the retention/usage walks in ``download_scan``. This
facade owns the jail layout, token validation and the public ``DownloadStore``
methods. A failure removes the temp/final leaf and raises a named error; an
unverified path is never returned. Symlinks are refused, not followed (A41/A61).

Staging for a persistent context lives in ``<root>/<profile_key>/.staging/
<session_id>/<epoch>``; usage counts published and staging separately so the quota
cannot double-count the transient copy.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from pagehand.adapters.fs.download_jail import (
    discard_paths,
    ensure_private_dirs,
    guard_chain,
    is_directory,
    is_link_path,
    is_regular,
    leaf,
    lstat_or_none,
    path_invalid,
    probe_path,
    quiet_discard,
    save_failed,
    token,
)
from pagehand.adapters.fs.download_publish import publish_leaf
from pagehand.adapters.fs.download_scan import (
    delete_profile_files,
    scan_usage,
    sweep_tree,
)
from pagehand.adapters.fs.secure_file import default_secure_file
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.downloads import (
    DeletedDownload,
    DownloadUsage,
    FileProbe,
    SavedDownload,
    SweepReport,
)
from pagehand.ports.secure_file import SecureFile

_STAGING_DIR = ".staging"


def _positive(value: int, field: str) -> int:
    """A zero/negative cap is a configuration failure, not a silent default."""
    if value < 1:
        raise PageHandError(
            ErrorCode.CONFIG_INVALID,
            "download store caps must be positive",
            details={"field": field, "value": value},
        )
    return value


class FsDownloadStore:
    """One jail per store root; paths are built only from validated components."""

    def __init__(
        self,
        root: Path,
        *,
        max_bytes: int,
        max_files: int,
        quota_bytes: int,
        retention_ms: int,
        staging_ttl_ms: int,
        secure: SecureFile | None = None,
    ) -> None:
        if not str(root).strip():
            raise PageHandError(
                ErrorCode.CONFIG_INVALID,
                "download root must not be empty",
                details={"field": "root"},
            )
        try:
            self._root = Path(root).expanduser().resolve()
        except OSError as exc:
            raise PageHandError(
                ErrorCode.CONFIG_INVALID,
                "download root is not resolvable",
                details={"field": "root", "reason": exc.strerror or str(exc)},
            ) from exc
        self._max_bytes = _positive(max_bytes, "max_bytes")
        self._max_files = _positive(max_files, "max_files")
        self._quota_bytes = _positive(quota_bytes, "quota_bytes")
        self._retention_ms = _positive(retention_ms, "retention_ms")
        self._staging_ttl_ms = _positive(staging_ttl_ms, "staging_ttl_ms")
        self._secure = secure or default_secure_file()

    @property
    def root(self) -> Path:
        """The resolved jail root (operator-visible; never an input to a tool)."""
        return self._root

    def prepare_staging(self, profile_key: str, session_id: str, epoch: int) -> str:
        """Create the persistent staging epoch, hardened before the engine writes."""
        key = token(profile_key, "profile_key")
        session = token(session_id, "session_id")
        if epoch < 0:
            raise PageHandError(
                ErrorCode.CONFIG_INVALID,
                "download staging epoch must be non-negative",
                details={"field": "epoch", "value": epoch},
            )
        target = self._root / key / _STAGING_DIR / session / str(epoch)
        ensure_private_dirs(self._secure, self._root, target)
        return str(target)

    def release_staging(self, profile_key: str, session_id: str) -> None:
        """Session close: remove this session's persistent staging tree, if any."""
        key = token(profile_key, "profile_key")
        session = token(session_id, "session_id")
        target = self._root / key / _STAGING_DIR / session
        guard_chain(self._root, target)
        info = lstat_or_none(target)
        if info is None:
            return
        if is_link_path(target, info) or not is_directory(info):
            raise path_invalid("path", "not_a_directory")
        try:
            shutil.rmtree(target)
        except FileNotFoundError:
            return
        except OSError as exc:
            raise save_failed("release_staging", exc, path=str(target)) from exc

    def temp_path(self, profile_key: str, session_id: str, download_id: str) -> str:
        """The same-filesystem ``.part-<download_id>`` leaf in the published session dir."""
        key = token(profile_key, "profile_key")
        session = token(session_id, "session_id")
        download = token(download_id, "download_id")
        session_dir = self._root / key / session
        ensure_private_dirs(self._secure, self._root, session_dir)
        return str(session_dir / f".part-{download}")

    def publish(
        self,
        temp: str,
        profile_key: str,
        session_id: str,
        name: str,
        *,
        overwrite: bool = False,
    ) -> SavedDownload:
        """Harden → hash → replace → verify; return only a proven path."""
        key = token(profile_key, "profile_key")
        session = token(session_id, "session_id")
        session_dir = self._root / key / session
        ensure_private_dirs(self._secure, self._root, session_dir)
        temp_path = Path(temp)
        guard_chain(self._root, temp_path)
        if temp_path.parent != session_dir:
            raise path_invalid("temp", "outside_session")
        try:
            return publish_leaf(
                self._secure,
                self._max_bytes,
                temp_path,
                session_dir,
                name,
                overwrite=overwrite,
            )
        except BaseException:
            quiet_discard(temp_path)
            raise

    def discard(self, *paths: str) -> None:
        """Delete temp/final leaves inside the jail; missing paths are ignored."""
        discard_paths(self._root, *paths)

    def probe(self, path: str) -> FileProbe:
        """``lstat`` facts for one path; a symlink is named, never followed."""
        return probe_path(Path(path))

    def delete(self, profile_key: str, session_id: str, name: str) -> DeletedDownload:
        """Unlink one published regular leaf; a missing leaf is idempotent."""
        key = token(profile_key, "profile_key")
        session = token(session_id, "session_id")
        safe = leaf(name)
        session_dir = self._root / key / session
        guard_chain(self._root, session_dir)
        target = session_dir / safe
        if target.parent != session_dir:
            raise path_invalid("name", "outside_session")
        info = lstat_or_none(target)
        if info is None:
            return DeletedDownload(deleted=0, bytes_freed=0, already_deleted=True)
        if is_link_path(target, info) or not is_regular(info):
            raise path_invalid("name", "target_not_regular")
        freed = info.st_size
        try:
            target.unlink()
        except FileNotFoundError:
            return DeletedDownload(deleted=0, bytes_freed=0, already_deleted=True)
        except OSError as exc:
            raise save_failed("delete", exc, path=str(target)) from exc
        return DeletedDownload(deleted=1, bytes_freed=freed)

    def delete_all(self, profile_key: str) -> DeletedDownload:
        """Remove every published leaf under this profile; never cross a profile."""
        key = token(profile_key, "profile_key")
        profile = self._root / key
        guard_chain(self._root, profile)
        return delete_profile_files(profile, self._max_files)

    def usage(self, profile_key: str, session_id: str) -> DownloadUsage:
        """Disk-true usage: published and staging are counted separately."""
        key = token(profile_key, "profile_key")
        session = token(session_id, "session_id")
        profile = self._root / key
        session_dir = profile / session
        guard_chain(self._root, session_dir)
        return scan_usage(profile, session_dir, max(1, 2 * self._max_files))

    def sweep(self, now_ms: int) -> SweepReport:
        """One bounded retention/TTL pass over the whole jail."""
        return sweep_tree(
            self._root,
            now_ms,
            retention_ms=self._retention_ms,
            staging_ttl_ms=self._staging_ttl_ms,
        )


__all__ = ["FsDownloadStore"]
