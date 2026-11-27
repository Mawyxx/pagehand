"""Body read verification — the one hash/length cache for spilled artifacts.

Split from ``network_bodies`` to keep each owner under the file-size law; the store
composes it by inheritance so a caller's ``store._verify`` / ``store._open`` seams and
the bounded ``_verified`` cache remain the same observable contract.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import BinaryIO

from pagehand.domain.errors import ErrorCode, PageHandError

_CHUNK = 1 << 20
VERIFY_CACHE_MAX = 256


class BodyReaderMixin:
    _root: Path
    _verified: dict[str, tuple[int, int]]

    def _open(self, target: Path) -> BinaryIO:
        """One open seam so a caller (and the byte-count test) can observe reads."""
        return target.open("rb")

    def _size_verified(self, target: Path) -> int:
        """Length from stat; the digest is checked once per (path, size, mtime).

        A 64 MB artifact paged at 256 KB must not re-hash 64 MB per page: the
        first read verifies, every later read trusts the cached identity and
        touches only the requested range.
        """
        stat = target.stat()
        key = str(target)
        if self._verified.get(key) == (stat.st_size, stat.st_mtime_ns):
            return stat.st_size
        size = self._verify(target) if self._content_addressed(target) else stat.st_size
        if len(self._verified) >= VERIFY_CACHE_MAX and key not in self._verified:
            self._verified.pop(next(iter(self._verified)))
        self._verified[key] = (stat.st_size, stat.st_mtime_ns)
        return size

    @staticmethod
    def _content_addressed(target: Path) -> bool:
        name = target.stem
        return len(name) == 64 and all(char in "0123456789abcdef" for char in name)

    def _verify(self, target: Path) -> int:
        """Return size and, for content-addressed leaves, reject a digest mismatch."""
        digest = hashlib.sha256()
        size = 0
        with self._open(target) as stream:
            for chunk in iter(lambda: stream.read(_CHUNK), b""):
                digest.update(chunk)
                size += len(chunk)
        if self._content_addressed(target) and digest.hexdigest() != target.stem:
            raise PageHandError(
                ErrorCode.ARTIFACT_READ_FAILED,
                "body artifact is corrupt",
                details={"path": str(target), "expected_sha256": target.stem},
            )
        return size


__all__ = ["BodyReaderMixin", "VERIFY_CACHE_MAX"]
