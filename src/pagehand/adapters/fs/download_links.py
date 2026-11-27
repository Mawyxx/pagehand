"""Download-jail link predicates — symlink, reparse point and Windows junction.

Why one owner: ``S_ISLNK`` misses a Windows junction (a directory reparse point),
and every guard/walk in the jail must answer the same question. Missing a junction
would let a published leaf or a walk follow it outside the jail (CWE-59), so the
predicates live here and nowhere else. Nothing here performs I/O beyond a
read-only ``lstat``/``isjunction`` probe.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def is_symlink(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode)


def is_regular(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode)


def is_directory(info: os.stat_result) -> bool:
    return stat.S_ISDIR(info.st_mode)


def is_reparse(info: os.stat_result) -> bool:
    """A Windows reparse point (junction/mount) that ``S_ISLNK`` does not name."""
    return bool(getattr(info, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)


def is_junction(path: Path) -> bool:
    """True for a junction; an unprobeable path is refused, never trusted."""
    probe = getattr(os.path, "isjunction", None)
    if probe is None:
        return False
    try:
        return bool(probe(path))
    except OSError:
        return True


def is_link_path(path: Path, info: os.stat_result) -> bool:
    """A symlink, reparse point or junction: never followed, always refused."""
    return is_symlink(info) or is_reparse(info) or (is_directory(info) and is_junction(path))


def entry_is_link(entry: os.DirEntry[str]) -> bool:
    """Directory-entry form of :func:`is_link_path`; a junction dir is skipped."""
    if entry.is_symlink():
        return True
    return entry.is_dir(follow_symlinks=False) and is_junction(Path(entry.path))


__all__ = [
    "FILE_ATTRIBUTE_REPARSE_POINT",
    "entry_is_link",
    "is_directory",
    "is_junction",
    "is_link_path",
    "is_regular",
    "is_reparse",
    "is_symlink",
]
