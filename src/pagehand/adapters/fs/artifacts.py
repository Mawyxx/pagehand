"""Filesystem artifact adapter — path-jailed NDJSON with verified private modes.

Every write goes through the one ``SecureFile`` port: the root becomes a private
directory, the temp leaf is hardened before the atomic replace, and the published
target is read back. A mode/DACL that cannot be verified is a named failure and the
temp/partial leaf is removed; the adapter never returns an unproven path.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from pagehand.adapters.fs.secure_file import default_secure_file, discard
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secure_file import FILE_MODE, FileKind, permission_unverified
from pagehand.ports.artifacts import ArtifactRef
from pagehand.ports.secure_file import FileSecurity, SecureFile

_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")


class FsArtifactStore:
    """Never concatenates a caller path; only a sanitized leaf under the root."""

    def __init__(
        self,
        root: Path,
        *,
        max_bytes: int = 8_000_000,
        secure: SecureFile | None = None,
    ) -> None:
        if max_bytes < 1:
            raise PageHandError(ErrorCode.CONFIG_INVALID, "artifact max_bytes must be positive")
        self._root = root
        self._max_bytes = max_bytes
        self._secure = secure or default_secure_file()
        self._security = FileSecurity(
            mechanism=self._secure.facts().mechanism,
            requested=FILE_MODE,
            verified=False,
            mode=None,
            aces=(),
            reason="no artifact write has been verified yet",
        )

    def security_facts(self) -> FileSecurity:
        """The last published write's read-back facts (never the requested mode)."""
        return self._security

    def write(self, name: str, rows: Sequence[Mapping[str, object]]) -> ArtifactRef:
        target = self._target(name)
        payload = bytearray()
        digest = hashlib.sha256()
        count = 0
        for row in rows:
            line = json.dumps(dict(row), sort_keys=True, separators=(",", ":"), default=str)
            chunk = (line + "\n").encode("utf-8")
            if len(payload) + len(chunk) > self._max_bytes:
                raise PageHandError(
                    ErrorCode.ARTIFACT_TOO_LARGE,
                    "artifact exceeds the configured byte cap",
                    details={"max_bytes": self._max_bytes, "rows": count},
                )
            payload.extend(chunk)
            digest.update(chunk)
            count += 1
        self._security = self._publish(target, payload)
        return ArtifactRef(
            path=str(target),
            bytes=len(payload),
            sha256=digest.hexdigest(),
            rows=count,
        )

    def _target(self, name: str) -> Path:
        if not name or not _NAME.fullmatch(name):
            raise PageHandError(
                ErrorCode.ARTIFACT_WRITE_FAILED,
                "artifact name must be a safe leaf",
                details={"name": name},
            )
        root = self._root.resolve()
        target = (root / name).resolve()
        if target.parent != root:
            raise PageHandError(
                ErrorCode.ARTIFACT_WRITE_FAILED,
                "artifact path escapes the jailed root",
                details={"name": name},
            )
        return target

    def _publish(self, target: Path, payload: bytearray) -> FileSecurity:
        root = target.parent
        temp: Path | None = None
        published = False
        try:
            root.mkdir(parents=True, exist_ok=True)
            self._secure.harden(root, FileKind.DIR)
            handle, temp_name = tempfile.mkstemp(dir=root, prefix=".artifact-", suffix=".tmp")
            temp = Path(temp_name)
            with os.fdopen(handle, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            self._secure.harden(temp, FileKind.FILE)
            temp.replace(target)
            published = True
            security = self._secure.verify(target)
            if not security.verified:
                raise permission_unverified(
                    security.reason or "artifact protection is unproven", path=str(target)
                )
        except OSError as exc:
            self._discard(temp, target if published else None)
            raise self._write_failed(target, exc) from exc
        except BaseException:
            self._discard(temp, target if published else None)
            raise
        return security

    @staticmethod
    def _discard(temp: Path | None, target: Path | None) -> None:
        if temp is not None:
            discard(temp)
        if target is not None:
            discard(target)

    def _write_failed(self, target: Path, exc: OSError) -> PageHandError:
        return PageHandError(
            ErrorCode.ARTIFACT_WRITE_FAILED,
            "artifact could not be written",
            details={"path": str(target), "reason": exc.strerror or str(exc)},
        )

    def delete(self, name: str) -> bool:
        """Explicit right-to-deletion for one artifact leaf."""
        target = self._target(name)
        try:
            target.unlink()
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise self._write_failed(target, exc) from exc
        return True

    def purge(self, *, older_than_ms: int, now_ms: int) -> int:
        """Retention owner: remove expired leaf artifacts; never escapes the root."""
        if older_than_ms < 0:
            raise PageHandError(ErrorCode.CONFIG_INVALID, "retention must be non-negative")
        cutoff = now_ms - older_than_ms
        removed = 0
        for path in self._leaves():
            try:
                modified_ms = int(path.stat().st_mtime * 1_000)
            except OSError:
                continue
            if modified_ms > cutoff:
                continue
            try:
                path.unlink()
            except OSError as exc:
                raise self._write_failed(path, exc) from exc
            removed += 1
        return removed

    def _leaves(self) -> list[Path]:
        """Root leaves plus the network stores' one-level directories (A63).

        A top-level-only scan silently skipped ``network_exports/`` and
        ``network_bodies/``, so the generic artifact retention never saw the
        files the network slice actually writes. Unknown subdirectories remain
        out of scope: this is not a recursive walk.
        """
        root = self._root
        if not root.is_dir():
            return []
        leaves = self._leaves_in(root)
        for name in ("network_exports", "network_bodies"):
            directory = root / name
            if directory.is_dir():
                leaves.extend(self._leaves_in(directory))
        return leaves

    @staticmethod
    def _leaves_in(directory: Path) -> list[Path]:
        leaves: list[Path] = []
        for path in directory.iterdir():
            try:
                if path.is_file() and _NAME.fullmatch(path.name):
                    leaves.append(path)
            except OSError:
                continue
        return leaves
