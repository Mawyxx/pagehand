"""Durable recording supervisor — the one OS lock and the phase owner (ADR 0069).

One disk root has one writer. The lock is a real OS lock held for the process
lifetime, so a dead process cannot keep it and a second process degrades instead
of appending to someone else's segment. The marker is written temp + fsync +
replace (``recording_disk``), so a reader sees either the old or the new state,
never a torn one. Startup reads the marker: a marker with ``clean_close != true``
means the previous owner died mid-run, and the bounded segment tail is scanned
and — if it ends mid-line — truncated back to the last ``\\n``. This is
process-crash safety, not power-loss safety (ADR 0069).

The disk primitives live in ``recording_disk.py`` (A11 split); this module owns
the lock, the recovery decision and the recount.
"""

from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import BinaryIO

from pagehand.adapters.fs.network_disk import FILE_NAME
from pagehand.adapters.fs.recording_disk import (
    _CHUNK,
    failed,
    prove_leaf,
    read_marker,
    scan_segment,
    write_marker,
)
from pagehand.adapters.fs.secure_file import default_secure_file, discard
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.recording import (
    RecordingState,
    RecoveryReport,
    check_ids_max,
    check_scan_bytes,
)
from pagehand.domain.secure_file import FileKind
from pagehand.ports.clock import Clock
from pagehand.ports.recording import RecordingLifecycle
from pagehand.ports.secure_file import SecureFile

LOCK_NAME = "recording.lock"
STATE_NAME = "recording.state.json"


class FsRecordingSupervisor:
    """The one durable recording owner for ``root`` (lock + marker + tail)."""

    def __init__(
        self,
        root: Path,
        *,
        clock: Clock,
        lifecycle: RecordingLifecycle,
        recovery_scan_max_bytes: int = 1 << 20,
        interrupted_ids_max: int = 100,
        pid: int | None = None,
        secure: SecureFile | None = None,
    ) -> None:
        self._root = root
        self._clock = clock
        self._lifecycle = lifecycle
        self._secure = secure or default_secure_file()
        self._scan_max = check_scan_bytes(recovery_scan_max_bytes)
        self._ids_max = check_ids_max(interrupted_ids_max)
        self._pid = os.getpid() if pid is None else pid
        self._lock = _OsLock(root / LOCK_NAME, self._secure)
        self._report: RecoveryReport | None = None
        self._released = False

    @property
    def root(self) -> Path:
        return self._root

    @property
    def segment(self) -> Path:
        return self._root / FILE_NAME

    @property
    def marker_path(self) -> Path:
        return self._root / STATE_NAME

    def recover(self) -> RecoveryReport:
        """Acquire the lock, decide the phase, repair the tail; idempotent."""
        if self._report is not None:
            return self._report
        self._root.mkdir(parents=True, exist_ok=True)
        self._secure.harden(self._root, FileKind.DIR)
        acquired = self._lock.acquire()
        present, marker = read_marker(self.marker_path)
        now_ms = self._clock.now_ms()
        state = self._lifecycle.begin(
            lock_held_elsewhere=not acquired,
            marker=marker,
            marker_present=present,
            now_ms=now_ms,
        )
        repaired_bytes = 0
        if state.interrupted:
            facts = scan_segment(self.segment, scan_max=self._scan_max)
            if facts.truncate_to is not None:
                repaired_bytes = truncate_segment(self.segment, facts.truncate_to, self._secure)
            state = self._lifecycle.attach_recovery(
                slices=facts.slices,
                tail_repaired=facts.truncate_to is not None,
                scan_truncated=facts.scan_truncated,
            )
        if state.writable:
            write_marker(self.marker_path, state, self._secure)
        self._report = RecoveryReport(
            state=state,
            lock_acquired=acquired,
            previous_owner_id=marker.owner_id if marker is not None else None,
            tail_repaired=state.tail_repaired,
            scan_truncated=state.scan_truncated,
            repaired_bytes=repaired_bytes,
        )
        return self._report

    def claim(self) -> RecordingState:
        """Mark this process as the live writer (fresh -> running)."""
        report = self.recover()
        state = self._lifecycle.claim(now_ms=self._clock.now_ms())
        if state.writable and not self._released:
            write_marker(self.marker_path, state, self._secure)
        self._report = replace(report, state=state)
        return state

    def heartbeat(self) -> None:
        """Refresh liveness; a heartbeat before recover holds no lock and writes nothing."""
        if self._report is None or self._released:
            return
        state = self._lifecycle.heartbeat(now_ms=self._clock.now_ms())
        if state.writable:
            write_marker(self.marker_path, state, self._secure)
        self._report = replace(self._report, state=state)

    def release(self, clean: bool) -> None:
        """Write the final marker, fsync it, then let the OS drop the lock."""
        if self._released:
            return
        if self._report is None:
            self._released = True
            self._lock.release()
            return
        state = self._lifecycle.release(clean=clean, now_ms=self._clock.now_ms())
        if state.writable:
            write_marker(self.marker_path, state, self._secure)
        self._released = True
        try:
            self._lock.release()
        finally:
            self._report = replace(self._report, state=state)

    def status(self) -> RecordingState:
        return self._lifecycle.state

    def recount(self, session_id: str) -> int:
        """Recompute the in-flight ids after a segment clear (A14, no repair)."""
        if not isinstance(session_id, str) or not session_id:
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "session_id must be a non-empty string",
                details={"param": "session_id"},
            )
        state = self._lifecycle.state
        if self._report is None or self._released or not state.writable:
            return 0
        if not state.interrupted:
            return 0
        facts = scan_segment(self.segment, scan_max=self._scan_max)
        updated = self._lifecycle.replace_slices(facts.slices)
        write_marker(self.marker_path, updated, self._secure)
        self._report = replace(self._report, state=updated)
        return len(facts.slices.get(session_id, ()))


def truncate_segment(path: Path, keep: int, secure: SecureFile) -> int:
    """Copy the complete prefix to a temp file, fsync, replace; never rewrite in place."""
    try:
        removed = path.stat().st_size - keep
        source = path.open("rb")
    except OSError as exc:
        raise failed(path, exc, reading=True) from exc
    temp: Path | None = None
    try:
        with source:
            handle, name = tempfile.mkstemp(dir=path.parent, prefix=".recording-", suffix=".tmp")
            temp = Path(name)
            with os.fdopen(handle, "wb") as sink:
                _copy_prefix(source, sink, keep)
        prove_leaf(temp, secure)
        temp.replace(path)
    except OSError as exc:
        if temp is not None:
            discard(temp)
        raise failed(path, exc) from exc
    except BaseException:
        if temp is not None:
            discard(temp)
        raise
    return max(0, removed)


def _copy_prefix(source: BinaryIO, sink: BinaryIO, keep: int) -> None:
    """Stream exactly the complete prefix; bounded memory, fsync at the end."""
    remaining = keep
    while remaining > 0:
        chunk = source.read(min(_CHUNK, remaining))
        if not chunk:
            break
        sink.write(chunk)
        remaining -= len(chunk)
    sink.flush()
    os.fsync(sink.fileno())


class _OsLock:
    """Process-lifetime exclusive lock; the OS releases it when the process dies."""

    def __init__(self, path: Path, secure: SecureFile) -> None:
        self._path = path
        self._secure = secure
        self._fd: int | None = None

    def acquire(self) -> bool:
        if self._fd is not None:
            return True
        try:
            fd = os.open(self._path, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as exc:
            raise failed(self._path, exc) from exc
        try:
            prove_leaf(self._path, self._secure)
        except BaseException:
            os.close(fd)
            raise
        try:
            _lock_fd(fd)
        except OSError:
            os.close(fd)
            return False
        self._fd = fd
        return True

    def release(self) -> None:
        fd = self._fd
        if fd is None:
            return
        self._fd = None
        try:
            _unlock_fd(fd)
        except OSError as exc:
            raise failed(self._path, exc) from exc
        finally:
            os.close(fd)


if sys.platform == "win32":
    import msvcrt

    def _lock_fd(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

    def _unlock_fd(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock_fd(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock_fd(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


__all__ = [
    "FILE_NAME",
    "LOCK_NAME",
    "STATE_NAME",
    "FsRecordingSupervisor",
    "truncate_segment",
]
