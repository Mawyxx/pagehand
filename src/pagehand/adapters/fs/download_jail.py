"""Download-jail helpers — one owner for leaf safety, protection and hashing.

The filesystem download adapter is the only writer of the quarantine jail. This
module holds the mechanics it shares between methods so that each public store
method stays thin (K2/A11): token/leaf validation, the resolve-under-root guard,
directory hardening through the ``SecureFile`` port (ADR 0070), the one-pass
sha256, and cleanup. Nothing here decides download policy and nothing imports
``application`` (K1/A04).

A caller-supplied leaf is strict (never rewritten); a browser-suggested leaf is
repaired by ``domain.download_name`` first. Every path is built from a validated
token under the resolved store root, and an existing symlink component is a
refusal, never a follow (A41/CWE-59).
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from pagehand.adapters.fs.download_links import (
    FILE_ATTRIBUTE_REPARSE_POINT,
    entry_is_link,
    is_directory,
    is_junction,
    is_link_path,
    is_regular,
    is_reparse,
    is_symlink,
)
from pagehand.domain.download_name import caller_name_problem, sanitize_download_name
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secure_file import FileKind, permission_unverified
from pagehand.ports.downloads import FileProbe
from pagehand.ports.secure_file import FileSecurity, SecureFile

CHUNK_BYTES = 1024 * 1024
PART_PREFIX = ".part-"
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def path_invalid(field: str, reason: str) -> PageHandError:
    """One named path refusal; the detail names the field, never an outside path."""
    return PageHandError(
        ErrorCode.DOWNLOAD_PATH_INVALID,
        "download path is not safe",
        details={"field": field, "reason": reason},
    )


def save_failed(action: str, exc: OSError, *, path: str | None = None) -> PageHandError:
    """Map a filesystem failure to the one publish/staging failure class."""
    details: dict[str, object] = {"action": action, "reason": exc.strerror or str(exc)}
    if path is not None:
        details["path"] = path
    return PageHandError(
        ErrorCode.DOWNLOAD_SAVE_FAILED,
        "download could not be written",
        details=details,
    )


def too_large(observed: int, max_bytes: int) -> PageHandError:
    """The store's last-line byte cap; the application normally decides first."""
    return PageHandError(
        ErrorCode.DOWNLOAD_TOO_LARGE,
        "download exceeds the per-file byte cap",
        details={"bytes": observed, "max_bytes": max_bytes},
    )


def token(value: str, field: str) -> str:
    """A partition component (profile key, session id, download id) or a refusal."""
    if not _TOKEN.fullmatch(value):
        raise path_invalid(field, "not_a_token")
    return value


def leaf(name: str) -> str:
    """A caller-supplied leaf used verbatim after the strict domain check."""
    problem = caller_name_problem(name)
    if problem is not None:
        raise path_invalid("name", problem)
    return name


def publishable(name: str) -> str:
    """Defense in depth: strict check, then the total sanitizer for the written leaf.

    A refused caller name is never masked by the repair; the sanitizer only trims
    the forms the platform cannot publish (leading dots, trailing dot/space).
    """
    problem = caller_name_problem(name)
    if problem is not None:
        raise path_invalid("name", problem)
    safe = sanitize_download_name(name, fallback_id=name)
    safe_problem = caller_name_problem(safe)
    if safe_problem is not None:
        raise path_invalid("name", safe_problem)
    return safe


def lstat_or_none(path: Path) -> os.stat_result | None:
    """``lstat`` without follow; a missing path is a fact, other errors are named."""
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise save_failed("probe", exc, path=str(path)) from exc


def probe_path(path: Path) -> FileProbe:
    """Read-only facts for one path; a link/junction is reported, never resolved."""
    info = lstat_or_none(path)
    if info is None:
        return FileProbe(exists=False, regular=False, symlink=False, bytes=None)
    if is_link_path(path, info):
        return FileProbe(exists=True, regular=False, symlink=True, bytes=None)
    if is_regular(info):
        return FileProbe(exists=True, regular=True, symlink=False, bytes=info.st_size)
    return FileProbe(exists=True, regular=False, symlink=False, bytes=None)


def guard_under(root: Path, target: Path) -> None:
    """Lexical containment in the resolved root; no ``..`` can survive it."""
    if target != root and root not in target.parents:
        raise path_invalid("path", "outside_root")


def guard_chain(root: Path, target: Path) -> None:
    """Every existing component from root to target must not be a link/junction."""
    guard_under(root, target)
    current = target
    while True:
        info = lstat_or_none(current)
        if info is not None and is_link_path(current, info):
            raise path_invalid("path", "symlink_component")
        if current == root:
            return
        current = current.parent


def ensure_private_dirs(secure: SecureFile, root: Path, target: Path) -> None:
    """Create every missing level from the root down, hardening each one."""
    guard_under(root, target)
    _ensure_private_dir(secure, root)
    pending: list[Path] = []
    current = target
    while current != root:
        pending.append(current)
        current = current.parent
    for directory in reversed(pending):
        _ensure_private_dir(secure, directory)


def _ensure_private_dir(secure: SecureFile, path: Path) -> None:
    """One directory: reject a link/junction/non-dir, create it, then harden."""
    info = lstat_or_none(path)
    if info is None:
        _make_dir(path)
    else:
        _require_directory(path, info)
    applied = secure.harden(path, FileKind.DIR)
    observed = secure.verify(path)
    if not applied.verified or not observed.verified:
        raise permission_unverified(
            observed.reason or applied.reason or "directory protection is unproven",
            path=str(path),
        )


def _require_directory(path: Path, info: os.stat_result) -> None:
    if is_link_path(path, info) or not is_directory(info):
        raise path_invalid("path", "not_a_directory")


def _make_dir(path: Path) -> None:
    """Create the directory, then prove the created node is a real directory."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise save_failed("prepare_staging", exc, path=str(path)) from exc
    info = lstat_or_none(path)
    if info is None:
        raise save_failed(
            "prepare_staging",
            FileNotFoundError("directory vanished after creation"),
            path=str(path),
        )
    _require_directory(path, info)


def harden_file(secure: SecureFile, path: Path) -> FileSecurity:
    """Harden the temp leaf before hashing; the read-back fact is the only proof."""
    applied = secure.harden(path, FileKind.FILE)
    observed = secure.verify(path)
    if not applied.verified or not observed.verified:
        raise permission_unverified(
            observed.reason or applied.reason or "file protection is unproven",
            path=str(path),
        )
    return observed


def hash_file(path: Path, max_bytes: int) -> tuple[int, str]:
    """Stream sha256 and bytes in one pass; the cap aborts before an unbounded read."""
    total = 0
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            while chunk := stream.read(CHUNK_BYTES):
                total += len(chunk)
                if total > max_bytes:
                    raise too_large(total, max_bytes)
                digest.update(chunk)
    except PageHandError:
        raise
    except OSError as exc:
        raise save_failed("publish", exc, path=str(path)) from exc
    return total, digest.hexdigest()


def inside_root(root: Path, path: Path) -> bool:
    """True when the lexical path and its resolved parent both stay under root."""
    if path == root:
        return True
    if root not in path.parents:
        return False
    try:
        parent = path.parent.resolve()
    except OSError:
        return False
    return parent == root or root in parent.parents


def discard_paths(root: Path, *paths: str) -> None:
    """Delete only jail paths; a missing leaf is ignored, other errors are named."""
    for raw in paths:
        path = Path(raw)
        if not inside_root(root, path):
            raise path_invalid("path", "outside_root")
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise save_failed("discard", exc, path=str(path)) from exc


def quiet_discard(*paths: Path | None) -> None:
    """Failure-path cleanup that must not mask the primary named error."""
    for path in paths:
        if path is None:
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError:
            continue


__all__ = [
    "CHUNK_BYTES",
    "FILE_ATTRIBUTE_REPARSE_POINT",
    "PART_PREFIX",
    "discard_paths",
    "ensure_private_dirs",
    "entry_is_link",
    "guard_chain",
    "guard_under",
    "harden_file",
    "hash_file",
    "inside_root",
    "is_directory",
    "is_junction",
    "is_link_path",
    "is_regular",
    "is_reparse",
    "is_symlink",
    "leaf",
    "lstat_or_none",
    "path_invalid",
    "probe_path",
    "publishable",
    "quiet_discard",
    "save_failed",
    "token",
    "too_large",
]
