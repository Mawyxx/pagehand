"""Durable NDJSON mirror — append-only, bounded, per-session segment (A63/A42).

One file per recorder root: ``network.ndjson``. Each line is one complete JSON
object; an update appends a second line for the same ``request_id`` and replay
is last-wins. ``session_id`` is written in the line (not in the agent-visible
record) so a retention sweep or ``clear(disk=true)`` can remove exactly one
session/tab segment and nothing else.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from pagehand.adapters.fs.secure_file import default_secure_file, discard
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network import NetworkRecord
from pagehand.domain.network_retention import (
    PurgeReport,
    check_max_bytes,
    check_retention_ms,
)
from pagehand.domain.secure_file import FILE_MODE, FileKind, permission_unverified
from pagehand.ports.secure_file import FileSecurity, SecureFile

FILE_NAME = "network.ndjson"


class FsNetworkDisk:
    """The one durable writer/reader for the mirror; no whole-record buffering."""

    def __init__(
        self,
        root: Path,
        *,
        max_bytes: int,
        secure: SecureFile | None = None,
    ) -> None:
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1:
            raise PageHandError(
                ErrorCode.CONFIG_INVALID,
                "durable network max_bytes must be positive",
                details={"param": "max_bytes", "min": 1},
            )
        self._root = root
        self._max_bytes = max_bytes
        self._secure = secure or default_secure_file()
        self._security = FileSecurity(
            mechanism=self._secure.facts().mechanism,
            requested=FILE_MODE,
            verified=False,
            mode=None,
            aces=(),
            reason="no durable segment write has been verified yet",
        )

    def security_facts(self) -> FileSecurity:
        """The last durable segment's read-back facts (not the requested mode)."""
        return self._security

    @property
    def path(self) -> Path:
        return self._root / FILE_NAME

    @property
    def max_bytes(self) -> int:
        return self._max_bytes

    def append(self, session_id: str, record: NetworkRecord) -> int | None:
        """Append one complete line; ``None`` means the segment cap is reached."""
        payload = record.to_dict()
        payload["session_id"] = session_id
        line = json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n"
        data = line.encode("utf-8")
        target = self.path
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            self._secure.harden(target.parent, FileKind.DIR)
            created = self._create_leaf(target)
            try:
                self._harden_before_write(target)
            except BaseException:
                if created:
                    discard(target)
                raise
            total = target.stat().st_size
            if total + len(data) > self._max_bytes:
                if created:
                    discard(target)  # a line larger than the cap leaves no segment
                return None
            with target.open("ab") as stream:
                stream.write(data)
            # Post-write read-back. A pre-existing segment is never removed here:
            # old records stay even when a later harden/verify fails.
            self._security = self._secure.verify(target)
            if not self._security.verified:
                raise permission_unverified(
                    self._security.reason or "segment protection is unproven",
                    path=str(target),
                )
        except OSError as exc:
            raise self._failed(target, exc) from exc
        return len(data)

    def _create_leaf(self, target: Path) -> bool:
        """Create the segment 0600 before any byte; True only for this call's leaf."""
        try:
            descriptor = os.open(
                target,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_APPEND,
                FILE_MODE,
            )
        except FileExistsError:
            return False
        os.close(descriptor)
        return True

    def _harden_before_write(self, target: Path) -> FileSecurity:
        """Harden and independently read back before the first byte lands."""
        self._secure.harden(target, FileKind.FILE)
        security = self._secure.verify(target)
        if not security.verified:
            raise permission_unverified(
                security.reason or "segment protection is unproven", path=str(target)
            )
        return security

    def segment_bytes(self) -> dict[str, int]:
        """Bytes per session for the *current* file; counters are resynced."""
        totals: dict[str, int] = {}
        for raw, parsed in self._lines():
            session_id = parsed.get("session_id")
            if isinstance(session_id, str) and session_id:
                totals[session_id] = totals.get(session_id, 0) + len(raw)
        return totals

    def clear_segment(self, session_id: str, tab_id: str | None = None) -> PurgeReport:
        """Remove only matching lines; unparseable lines are preserved."""
        kept: list[bytes] = []
        removed = 0
        removed_bytes = 0
        for raw, parsed in self._lines():
            match = parsed.get("session_id") == session_id and (
                tab_id is None or parsed.get("tab_id") == tab_id
            )
            if match:
                removed += 1
                removed_bytes += len(raw)
                continue
            kept.append(raw)
        if removed:
            self._rewrite(b"".join(kept))
        return PurgeReport(removed=removed, bytes=removed_bytes)

    def purge(
        self,
        *,
        older_than_ms: int,
        now_ms: int,
        max_bytes: int | None = None,
    ) -> PurgeReport:
        """Delete an expired file or shed oldest lines until the cap holds."""
        check_retention_ms(older_than_ms)
        limit = check_max_bytes(max_bytes)
        target = self.path
        if not target.is_file():
            return PurgeReport(removed=0, bytes=0)
        try:
            stat = target.stat()
        except OSError as exc:
            raise self._failed(target, exc) from exc
        modified_ms = int(stat.st_mtime * 1_000)
        if modified_ms <= now_ms - older_than_ms:
            try:
                target.unlink()
            except OSError as exc:
                raise self._failed(target, exc) from exc
            return PurgeReport(removed=1, bytes=stat.st_size)
        if limit is None or stat.st_size <= limit:
            return PurgeReport(removed=0, bytes=0)
        lines = [raw for raw, _ in self._lines()]
        remaining = sum(len(raw) for raw in lines)
        removed = 0
        removed_bytes = 0
        index = 0
        while remaining > limit and index < len(lines):
            raw = lines[index]
            if not raw.endswith(b"\n"):
                break
            remaining -= len(raw)
            removed_bytes += len(raw)
            removed += 1
            index += 1
        if removed:
            self._rewrite(b"".join(lines[index:]))
        return PurgeReport(removed=removed, bytes=removed_bytes, truncated=bool(removed))

    # -- internals ---------------------------------------------------------

    def _lines(self) -> list[tuple[bytes, dict[str, object]]]:
        target = self.path
        try:
            raw = target.read_bytes() if target.is_file() else b""
        except OSError as exc:
            raise self._failed(target, exc) from exc
        entries: list[tuple[bytes, dict[str, object]]] = []
        for line in raw.splitlines(keepends=True):
            parsed = _parse(line)
            entries.append((line, parsed))
        return entries

    def _rewrite(self, data: bytes) -> None:
        root = self._root
        target = self.path
        temp: Path | None = None
        try:
            root.mkdir(parents=True, exist_ok=True)
            self._secure.harden(root, FileKind.DIR)
            handle, temp_name = tempfile.mkstemp(dir=root, prefix=".network-", suffix=".tmp")
            temp = Path(temp_name)
            with os.fdopen(handle, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            self._secure.harden(temp, FileKind.FILE)
            security = self._secure.verify(temp)
            if not security.verified:
                raise permission_unverified(
                    security.reason or "rewrite protection is unproven", path=str(target)
                )
            temp.replace(target)
            self._security = security
        except OSError as exc:
            if temp is not None:
                discard(temp)
            raise self._failed(target, exc) from exc
        except BaseException:
            if temp is not None:
                discard(temp)
            raise

    def _failed(self, target: Path, exc: OSError) -> PageHandError:
        return PageHandError(
            ErrorCode.ARTIFACT_WRITE_FAILED,
            "durable network segment could not be written",
            details={"path": str(target), "reason": exc.strerror or str(exc)},
        )


def _parse(line: bytes) -> dict[str, object]:
    try:
        parsed = json.loads(line)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


__all__ = ["FILE_NAME", "FsNetworkDisk"]
