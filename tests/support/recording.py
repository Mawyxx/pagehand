"""Recording-supervision fixtures shared by the unit and crash integration tests.

The helpers write the same marker shape the adapter writes (``RecordingState``
owns the mapping) and a plain NDJSON segment, so a test can prepare a durable
root without a fake supervisor: the production adapter then recovers it.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path

from pagehand.adapters.fs.recording_state import STATE_NAME, FsRecordingSupervisor
from pagehand.application.recording import RecordingMachine
from pagehand.domain.recording import RecordingPhase, RecordingState
from tests.fakes.clock import FakeClock

SEGMENT_NAME = "network.ndjson"


def marker(**overrides: object) -> RecordingState:
    fields: dict[str, object] = {
        "phase": RecordingPhase.RUNNING,
        "owner_id": "prev_owner",
        "pid": 4242,
        "started_ms": 1_000,
        "heartbeat_ms": 2_000,
        "clean_close": False,
    }
    fields.update(overrides)
    return RecordingState(**fields)  # type: ignore[arg-type]


def write_marker(root: Path, **overrides: object) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / STATE_NAME
    path.write_text(json.dumps(marker(**overrides).to_dict()) + "\n", encoding="utf-8")
    return path


def load_marker(root: Path) -> dict[str, object]:
    parsed = json.loads((root / STATE_NAME).read_text(encoding="utf-8"))
    assert isinstance(parsed, dict)
    return parsed


def record_line(
    request_id: str,
    *,
    session_id: str = "s_crash",
    status: int | None = None,
    failed: bool = False,
) -> dict[str, object]:
    return {
        "request_id": request_id,
        "session_id": session_id,
        "status": status,
        "failed": failed,
        "method": "GET",
        "url": "https://app.test/x",
    }


def write_segment(root: Path, lines: Iterable[Mapping[str, object]]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / SEGMENT_NAME
    text = "".join(json.dumps(dict(line), sort_keys=True) + "\n" for line in lines)
    path.write_bytes(text.encode("utf-8"))
    return path


def append_raw(root: Path, data: bytes) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / SEGMENT_NAME
    with path.open("ab") as stream:
        stream.write(data)
    return path


def segment_lines(root: Path) -> list[bytes]:
    path = root / SEGMENT_NAME
    if not path.exists():
        return []
    return [line for line in path.read_bytes().split(b"\n") if line]


def supervisor(
    root: Path,
    *,
    owner_id: str = "test_owner",
    pid: int = 4243,
    clock: FakeClock | None = None,
    interrupted_ids_max: int = 100,
    recovery_scan_max_bytes: int = 1 << 20,
) -> FsRecordingSupervisor:
    return FsRecordingSupervisor(
        root,
        clock=clock or FakeClock(),
        lifecycle=RecordingMachine(
            owner_id=owner_id, pid=pid, interrupted_ids_max=interrupted_ids_max
        ),
        interrupted_ids_max=interrupted_ids_max,
        recovery_scan_max_bytes=recovery_scan_max_bytes,
        pid=pid,
    )
