"""Recording disk primitives — atomic marker, bounded tail scan and repair.

The filesystem half of ``FsRecordingSupervisor`` (ADR 0069): write the marker
temp + fsync + replace, read it strictly (an unreadable/corrupt marker is an
interruption, never a guess), scan a bounded segment tail and truncate an
incomplete last line by copying the complete prefix to a fresh file. Process-
crash safety only; power-loss safety is not claimed. No lifecycle decision lives
here — the supervisor asks the pure machine and persists the result.

Split out of ``recording_state.py`` for the 300-line gate (A11); the supervisor
remains the one owner of the lock and the phase.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from pagehand.adapters.fs.secure_file import discard
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.recording import RecordingState, in_flight_slices
from pagehand.domain.secure_file import FileKind, permission_unverified
from pagehand.ports.secure_file import SecureFile

_CHUNK = 1 << 20


@dataclass(frozen=True, slots=True)
class TailFacts:
    """What the bounded scan saw: in-flight slices plus repair facts."""

    slices: dict[str, tuple[str, ...]]
    truncate_to: int | None
    scan_truncated: bool


def scan_segment(path: Path, *, scan_max: int) -> TailFacts:
    """Read a bounded tail, drop an incomplete last line, replay in-flight ids."""
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return TailFacts(slices={}, truncate_to=None, scan_truncated=False)
    except OSError as exc:
        raise failed(path, exc) from exc
    if size == 0:
        return TailFacts(slices={}, truncate_to=None, scan_truncated=False)
    start = max(0, size - scan_max)
    try:
        with path.open("rb") as stream:
            stream.seek(start)
            data = stream.read()
    except OSError as exc:
        raise failed(path, exc) from exc
    truncate_to: int | None = None
    if not data.endswith(b"\n"):
        cut = data.rfind(b"\n")
        if cut < 0:
            # One unfinished record larger than the window: report, never guess.
            return TailFacts(slices={}, truncate_to=None, scan_truncated=True)
        data = data[: cut + 1]
        truncate_to = start + cut + 1
    lines = data.split(b"\n")[:-1]
    if start > 0 and lines:
        # The window may begin inside a record; its tail fragment is not a line.
        lines = lines[1:]
    return TailFacts(
        slices=in_flight_slices(lines),
        truncate_to=truncate_to,
        scan_truncated=start > 0,
    )


def write_marker(path: Path, state: RecordingState, secure: SecureFile) -> None:
    payload = json.dumps(state.to_dict(), sort_keys=True, separators=(",", ":")).encode("utf-8")
    parent = path.parent
    temp: Path | None = None
    try:
        parent.mkdir(parents=True, exist_ok=True)
        secure.harden(parent, FileKind.DIR)
        handle, name = tempfile.mkstemp(dir=parent, prefix=".recording-", suffix=".tmp")
        temp = Path(name)
        with os.fdopen(handle, "wb") as stream:
            stream.write(payload)
            stream.write(b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        prove_leaf(temp, secure)
        temp.replace(path)
        fsync_dir(parent)
    except OSError as exc:
        if temp is not None:
            discard(temp)
        raise failed(path, exc) from exc
    except BaseException:
        if temp is not None:
            discard(temp)
        raise


def prove_leaf(path: Path, secure: SecureFile) -> None:
    """Harden the created leaf and read the protection back; never trust the request."""
    secure.harden(path, FileKind.FILE)
    security = secure.verify(path)
    if not security.verified:
        raise permission_unverified(
            security.reason or "recording leaf protection is unproven", path=str(path)
        )


def read_marker(path: Path) -> tuple[bool, RecordingState | None]:
    """``(present, marker)``; an unreadable or corrupt marker is an interruption."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return False, None
    except OSError:
        return True, None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return True, None
    if not isinstance(parsed, dict):
        return True, None
    return True, RecordingState.from_dict(parsed)


def fsync_dir(directory: Path) -> None:
    """POSIX makes a rename durable by fsyncing the directory; Windows has no such call."""
    if sys.platform == "win32":
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def failed(path: Path, exc: OSError, *, reading: bool = False) -> PageHandError:
    code = ErrorCode.ARTIFACT_READ_FAILED if reading else ErrorCode.ARTIFACT_WRITE_FAILED
    message = (
        "recording supervision state could not be read"
        if reading
        else "recording supervision state could not be persisted"
    )
    return PageHandError(
        code,
        message,
        details={"path": str(path), "reason": exc.strerror or str(exc)},
    )


__all__ = [
    "TailFacts",
    "failed",
    "fsync_dir",
    "prove_leaf",
    "read_marker",
    "scan_segment",
    "write_marker",
]
