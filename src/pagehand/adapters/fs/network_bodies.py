"""Filesystem body artifact store — jailed, 0600, bounded, streamed (A61/A42)."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import BinaryIO

from pagehand.adapters.fs.body_reader import BodyReaderMixin
from pagehand.adapters.fs.secure_file import (
    default_secure_file,
    discard,
    unverified_fact,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network_body import BodyRef
from pagehand.domain.network_retention import (
    FileFact,
    PurgeReport,
    check_max_bytes,
    check_retention_ms,
    plan_purge,
)
from pagehand.domain.secure_file import FILE_MODE, FileKind, permission_unverified
from pagehand.ports.secure_file import FileSecurity, SecureFile

_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")


class FsBodyStore(BodyReaderMixin):
    """Content-addressed leaf under one root; never concatenates a caller path."""

    def __init__(
        self,
        root: Path,
        *,
        max_bytes: int = 67_108_864,
        secure: SecureFile | None = None,
    ) -> None:
        if max_bytes < 1:
            raise PageHandError(ErrorCode.CONFIG_INVALID, "body max_bytes must be positive")
        self._root = root
        self._max_bytes = max_bytes
        self._secure = secure or default_secure_file()
        self._security = unverified_fact(
            self._secure, FILE_MODE, "no body write has been verified yet"
        )
        self._verified: dict[str, tuple[int, int]] = {}

    def security_facts(self) -> FileSecurity:
        """The last published body's read-back facts (not the requested mode)."""
        return self._security

    @property
    def max_bytes(self) -> int:
        return self._max_bytes

    def write(self, body: bytes) -> BodyRef:
        """Small-caller convenience; the streaming path is the real owner."""
        return self.write_stream((body,), total_hint=len(body))

    def write_stream(self, chunks: Iterable[bytes], *, total_hint: int | None = None) -> BodyRef:
        """Stream to a temp leaf while enforcing the cap; never buffers the body."""
        if total_hint is not None and total_hint > self._max_bytes:
            raise self._too_large(total_hint)
        root = self._root.resolve()
        temp: Path | None = None
        target: Path | None = None
        published = False
        try:
            root.mkdir(parents=True, exist_ok=True)
            self._secure.harden(root, FileKind.DIR)
            handle, temp_name = tempfile.mkstemp(dir=root, prefix=".body-", suffix=".tmp")
            temp = Path(temp_name)
            digest, total = self._stream(handle, chunks)
            self._secure.harden(temp, FileKind.FILE)
            target = self._target(f"{digest}.bin")
            temp.replace(target)
            published = True
            security = self._secure.verify(target)
            if not security.verified:
                raise permission_unverified(
                    security.reason or "body protection is unproven", path=str(target)
                )
        except OSError as exc:
            self._discard(temp, target if published else None)
            raise self._write_failed(temp or root, exc) from exc
        except BaseException:
            self._discard(temp, target if published else None)
            raise
        self._security = security
        return BodyRef(path=str(target), bytes=total)

    def _stream(self, handle: int, chunks: Iterable[bytes]) -> tuple[str, int]:
        """Write the bounded stream and return (sha256 hex, bytes); no buffering."""
        digest = hashlib.sha256()
        total = 0
        with os.fdopen(handle, "wb") as stream:
            for chunk in chunks:
                total += len(chunk)
                if total > self._max_bytes:
                    raise self._too_large(total)
                digest.update(chunk)
                stream.write(chunk)
            stream.flush()
            os.fsync(stream.fileno())
        return digest.hexdigest(), total

    @staticmethod
    def _discard(temp: Path | None, target: Path | None) -> None:
        if temp is not None:
            discard(temp)
        if target is not None:
            discard(target)

    def read(self, ref: str) -> bytes:
        target = self._resolve(ref)
        try:
            return target.read_bytes()
        except OSError as exc:
            raise PageHandError(
                ErrorCode.ARTIFACT_READ_FAILED,
                "body artifact could not be read",
                details={"path": str(target), "reason": exc.strerror or str(exc)},
            ) from exc

    def read_range(self, ref: str, offset: int, limit: int) -> bytes:
        """Read one bounded slice; hash/length checked, never the whole artifact in memory."""
        if (
            isinstance(offset, bool)
            or not isinstance(offset, int)
            or offset < 0
            or isinstance(limit, bool)
            or not isinstance(limit, int)
            or limit < 1
        ):
            raise PageHandError(
                ErrorCode.ARTIFACT_READ_FAILED,
                "body range is invalid",
                details={"offset": offset, "limit": limit},
            )
        target = self._resolve(ref)
        try:
            size = self._size_verified(target)
            with self._open(target) as stream:
                stream.seek(offset)
                chunk = stream.read(limit)
        except OSError as exc:
            raise PageHandError(
                ErrorCode.ARTIFACT_READ_FAILED,
                "body artifact could not be read",
                details={"path": str(target), "reason": exc.strerror or str(exc)},
            ) from exc
        expected = max(0, min(limit, size - offset))
        if len(chunk) != expected:
            raise PageHandError(
                ErrorCode.ARTIFACT_READ_FAILED,
                "body artifact range is inconsistent with its length",
                details={"path": str(target), "offset": offset, "expected": expected},
            )
        return chunk

    def _open(self, target: Path) -> BinaryIO:
        """One open seam so a caller (and the byte-count test) can observe reads."""
        return target.open("rb")

    def purge(
        self,
        *,
        older_than_ms: int,
        now_ms: int,
        max_bytes: int | None = None,
    ) -> PurgeReport:
        """Remove expired/overflowing body leaves; never escapes the jail."""
        check_retention_ms(older_than_ms)
        limit = check_max_bytes(max_bytes)
        files = self._facts()
        plan = plan_purge(
            files,
            now_ms=now_ms,
            retention_ms=older_than_ms,
            max_bytes=limit,
        )
        sizes = {fact.name: fact.size for fact in files}
        removed = 0
        removed_bytes = 0
        for name in (*plan.expired, *plan.overflow):
            target = self._target(name, code=ErrorCode.ARTIFACT_READ_FAILED)
            try:
                target.unlink()
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise self._write_failed(target, exc) from exc
            removed += 1
            removed_bytes += sizes.get(name, 0)
            self._verified.pop(str(target), None)
        return PurgeReport(removed=removed, bytes=removed_bytes, truncated=plan.truncated)

    def delete(self, ref: str) -> bool:
        """Explicit right-to-deletion for one spilled body leaf (idempotent)."""
        target = self._resolve(ref)
        try:
            target.unlink()
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise self._write_failed(target, exc) from exc
        self._verified.pop(str(target), None)
        return True

    def _facts(self) -> list[FileFact]:
        root = self._root
        if not root.is_dir():
            return []
        facts: list[FileFact] = []
        for path in root.iterdir():
            if path.name.startswith(".") or not _NAME.fullmatch(path.name):
                continue
            try:
                if not path.is_file():
                    continue
                stat = path.stat()
            except OSError:
                continue
            facts.append(
                FileFact(
                    name=path.name,
                    size=stat.st_size,
                    modified_ms=int(stat.st_mtime * 1_000),
                )
            )
        return facts

    def _too_large(self, total: int) -> PageHandError:
        return PageHandError(
            ErrorCode.ARTIFACT_TOO_LARGE,
            "body exceeds the artifact cap",
            details={"bytes": total, "max_bytes": self._max_bytes},
        )

    def _write_failed(self, target: Path, exc: OSError) -> PageHandError:
        return PageHandError(
            ErrorCode.ARTIFACT_WRITE_FAILED,
            "body artifact could not be written",
            details={"path": str(target), "reason": exc.strerror or str(exc)},
        )

    def _resolve(self, ref: str) -> Path:
        """One read/delete jail: leaf name plus an identical resolved path."""
        target = self._target(Path(ref).name, code=ErrorCode.ARTIFACT_READ_FAILED)
        if Path(ref).resolve() != target:
            raise PageHandError(
                ErrorCode.ARTIFACT_READ_FAILED,
                "body path escapes the jailed root",
                details={"name": Path(ref).name},
            )
        return target

    def _target(self, name: str, *, code: ErrorCode = ErrorCode.ARTIFACT_WRITE_FAILED) -> Path:
        if not name or not _NAME.fullmatch(name):
            raise PageHandError(
                code,
                "body name must be a safe leaf",
                details={"name": name},
            )
        root = self._root.resolve()
        target = (root / name).resolve()
        if target.parent != root:
            raise PageHandError(
                code,
                "body path escapes the jailed root",
                details={"name": name},
            )
        return target


__all__ = ["FsBodyStore"]
