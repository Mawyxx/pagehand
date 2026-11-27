"""Atomic publish for the download jail — target choice, hash and verified replace.

One owner for "turn a temp leaf into a published leaf": collide without overwrite,
refuse a non-regular target, harden the temp file, stream sha256+bytes in one
pass, replace atomically, then read the protection back (ADR 0070). A failure
deletes the temp and any partial final; a verified path is the only return. The
store facade owns the jail layout and calls this module once (K2/A11).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from pagehand.adapters.fs.download_jail import (
    PART_PREFIX,
    harden_file,
    hash_file,
    is_link_path,
    is_regular,
    leaf,
    lstat_or_none,
    path_invalid,
    publishable,
    quiet_discard,
    save_failed,
)
from pagehand.domain.download_name import MAX_COLLISION_ATTEMPTS, candidate_name
from pagehand.domain.secure_file import permission_unverified
from pagehand.ports.downloads import SavedDownload
from pagehand.ports.secure_file import FileSecurity, SecureFile


def _replace(source: Path, target: Path) -> None:
    """The one atomic rename seam (tests inject a failure here)."""
    source.replace(target)


def _suffix_token(temp: Path) -> str:
    """The collision suffix: the download id from ``.part-<id>`` or a stable hash."""
    name = temp.name
    if name.startswith(PART_PREFIX):
        candidate = name[len(PART_PREFIX) :]
        if candidate and all(char.isalnum() or char in "_-" for char in candidate):
            return candidate
    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]


def _leaf_state(target: Path) -> str:
    info = lstat_or_none(target)
    if info is None:
        return "missing"
    if is_link_path(target, info):
        return "symlink"
    if is_regular(info):
        return "regular"
    return "other"


def _candidate(safe: str, attempt: int, suffix: str) -> str:
    """A collision candidate is re-validated so a suffix cannot escape the leaf."""
    candidate = candidate_name(safe, attempt, suffix=suffix)
    if Path(candidate).name != candidate:
        raise path_invalid("name", "candidate_unsafe")
    return leaf(candidate)


def _choose_target(session_dir: Path, safe: str, overwrite: bool, suffix: str) -> Path:
    """Resolve the final leaf: collision suffixes, explicit overwrite only."""
    target = session_dir / safe
    state = _leaf_state(target)
    if state in {"symlink", "other"}:
        raise path_invalid("name", "target_not_regular")
    if state == "missing" or overwrite:
        return target
    for attempt in range(1, MAX_COLLISION_ATTEMPTS + 1):
        contender = session_dir / _candidate(safe, attempt, suffix)
        contender_state = _leaf_state(contender)
        if contender_state == "missing":
            return contender
        if contender_state in {"symlink", "other"}:
            raise path_invalid("name", "target_not_regular")
    contender = session_dir / _candidate(safe, MAX_COLLISION_ATTEMPTS + 1, suffix)
    if _leaf_state(contender) == "missing":
        return contender
    raise path_invalid("name", "collision_exhausted")


def _atomic_write(
    secure: SecureFile,
    max_bytes: int,
    temp: Path,
    target: Path,
) -> tuple[int, str, FileSecurity]:
    """Harden → hash → replace → verify; any failure deletes the temp/partial final."""
    replaced = False
    published = False
    try:
        harden_file(secure, temp)
        total, digest = hash_file(temp, max_bytes)
        info = lstat_or_none(temp)
        if info is None or not is_regular(info):
            raise save_failed(
                "publish",
                FileNotFoundError("temp leaf vanished during publish"),
                path=str(temp),
            )
        if info.st_size != total:
            raise save_failed(
                "publish",
                OSError("temp size changed while hashing"),
                path=str(temp),
            )
        try:
            _replace(temp, target)
        except OSError as exc:
            raise save_failed("publish", exc, path=str(target)) from exc
        replaced = True
        security = secure.verify(target)
        if not security.verified:
            raise permission_unverified(
                security.reason or "published protection is unproven",
                path=str(target),
            )
        published = True
        return total, digest, security
    finally:
        if not published:
            quiet_discard(temp, target if replaced else None)


def publish_leaf(
    secure: SecureFile,
    max_bytes: int,
    temp: Path,
    session_dir: Path,
    name: str,
    *,
    overwrite: bool,
) -> SavedDownload:
    """Publish one temp leaf as ``name`` inside the already-hardened session dir."""
    safe = publishable(name)
    info = lstat_or_none(temp)
    if info is None:
        raise save_failed(
            "publish",
            FileNotFoundError("temp leaf is missing"),
            path=str(temp),
        )
    if is_link_path(temp, info) or not is_regular(info):
        raise path_invalid("temp", "not_regular")
    target = _choose_target(session_dir, safe, overwrite, _suffix_token(temp))
    total, digest, security = _atomic_write(secure, max_bytes, temp, target)
    return SavedDownload(
        path=str(target),
        filename=target.name,
        bytes=total,
        sha256=digest,
        security=security,
    )


__all__ = ["publish_leaf"]
