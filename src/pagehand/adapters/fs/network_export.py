"""Filesystem network-export sink — jailed leaf, verified private, atomic, never uploads."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from collections.abc import Iterable
from pathlib import Path

from pagehand.adapters.fs.secure_file import default_secure_file, discard
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network_retention import (
    FileFact,
    PurgeReport,
    check_max_bytes,
    check_retention_ms,
    plan_purge,
)
from pagehand.domain.secure_file import FILE_MODE, FileKind, permission_unverified
from pagehand.ports.network_export import NetworkExportRef
from pagehand.ports.secure_file import FileSecurity, SecureFile

_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")
_UNIQUE_TRIES = 10_000


class FsNetworkExportSink:
    """Never concatenates a caller path; only a safe leaf under one root."""

    def __init__(self, root: Path, *, secure: SecureFile | None = None) -> None:
        self._root = root
        self._secure = secure or default_secure_file()
        self._security = FileSecurity(
            mechanism=self._secure.facts().mechanism,
            requested=FILE_MODE,
            verified=False,
            mode=None,
            aces=(),
            reason="no export write has been verified yet",
        )

    def security_facts(self) -> FileSecurity:
        """The last published export's read-back facts (not the requested mode)."""
        return self._security

    def write(self, name: str, chunks: Iterable[bytes]) -> NetworkExportRef:
        """Stream chunks to a temp leaf, then atomically publish a unique name."""
        target = self._target(name)
        root = target.parent
        temp: Path | None = None
        published = False
        digest = hashlib.sha256()
        total = 0
        try:
            root.mkdir(parents=True, exist_ok=True)
            self._secure.harden(root, FileKind.DIR)
            handle, temp_name = tempfile.mkstemp(dir=root, prefix=".export-", suffix=".tmp")
            temp = Path(temp_name)
            with os.fdopen(handle, "wb") as stream:
                for chunk in chunks:
                    total += len(chunk)
                    digest.update(chunk)
                    stream.write(chunk)
                stream.flush()
                os.fsync(stream.fileno())
            self._secure.harden(temp, FileKind.FILE)
            temp.replace(target)
            published = True
            security = self._secure.verify(target)
            if not security.verified:
                raise permission_unverified(
                    security.reason or "export protection is unproven", path=str(target)
                )
        except OSError as exc:
            self._discard(temp, target if published else None)
            raise self._failed(temp or root, exc) from exc
        except BaseException:
            self._discard(temp, target if published else None)
            raise
        self._security = security
        return NetworkExportRef(path=str(target), bytes=total, sha256=digest.hexdigest())

    @staticmethod
    def _discard(temp: Path | None, target: Path | None) -> None:
        if temp is not None:
            discard(temp)
        if target is not None:
            discard(target)

    def _target(self, name: str) -> Path:
        """Reject separators, drives and dot names before any filesystem touch."""
        candidate = self._leaf(name)
        if candidate.exists():
            candidate = self._unique(candidate.parent, name)
        return candidate

    def _leaf(self, name: str) -> Path:
        if not name or not _NAME.fullmatch(name) or name in {".", ".."} or Path(name).name != name:
            raise PageHandError(
                ErrorCode.POLICY_BLOCKED,
                "network export path must be a safe leaf under the export root",
                details={"param": "path"},
            )
        root = self._root.resolve()
        candidate = root / name
        if candidate.resolve().parent != root:
            raise PageHandError(
                ErrorCode.POLICY_BLOCKED,
                "network export path escapes the export root",
                details={"param": "path"},
            )
        return candidate

    def purge(
        self,
        *,
        older_than_ms: int,
        now_ms: int,
        max_bytes: int | None = None,
    ) -> PurgeReport:
        """Remove expired/overflowing exports; the jail is re-checked per leaf."""
        check_retention_ms(older_than_ms)
        limit = check_max_bytes(max_bytes)
        files = self._facts()
        plan = plan_purge(
            files,
            now_ms=now_ms,
            retention_ms=older_than_ms,
            max_bytes=limit,
        )
        facts = {fact.name: fact.size for fact in files}
        removed = 0
        removed_bytes = 0
        for name in (*plan.expired, *plan.overflow):
            target = self._leaf(name)
            try:
                target.unlink()
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise self._failed(target, exc) from exc
            removed += 1
            removed_bytes += facts.get(name, 0)
        return PurgeReport(removed=removed, bytes=removed_bytes, truncated=plan.truncated)

    def delete(self, name: str) -> bool:
        """Explicit right-to-deletion for one exported leaf (idempotent)."""
        target = self._leaf(name)
        try:
            target.unlink()
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise self._failed(target, exc) from exc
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

    def _unique(self, root: Path, name: str) -> Path:
        """Exports never overwrite each other (ARCH-M4 §8, T-831)."""
        original = Path(name)
        for index in range(1, _UNIQUE_TRIES):
            candidate = root / f"{original.stem}.{index}{original.suffix}"
            if not candidate.exists():
                return candidate
        raise PageHandError(
            ErrorCode.ARTIFACT_WRITE_FAILED,
            "network export name space is exhausted",
            details={"name": original.name},
        )

    def _failed(self, target: Path, exc: OSError) -> PageHandError:
        return PageHandError(
            ErrorCode.ARTIFACT_WRITE_FAILED,
            "network export could not be written",
            details={"path": str(target), "reason": exc.strerror or str(exc)},
        )


__all__ = ["FsNetworkExportSink"]
