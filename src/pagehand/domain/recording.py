"""Recording supervision vocabulary — phases, marker state, NDJSON replay.

One owner for the lifecycle names shared by the outbound port, the pure
application machine and the filesystem adapter (ADR 0069). No clock and no
filesystem here: the adapter persists whatever the machine decided, and the
NDJSON replay rule (one complete JSON object per line, last-wins per request id)
lives beside the record shape it replays.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum

from pagehand.domain.recording_bounds import check_ids_max, check_scan_bytes

# Public label values: page_net(stats).recording / page_meta(health).network.recording.
ON = "on"
INTERRUPTED = "interrupted"
DEGRADED = "degraded"


class RecordingPhase(StrEnum):
    """The five lifecycle states; the legal edges live in ``application.recording``."""

    CLEAN_START = "clean_start"
    RUNNING = "running"
    CRASHED = "crashed"
    RECOVERED = "recovered"
    DEGRADED = "degraded"


@dataclass(frozen=True, slots=True)
class RecordingState:
    """The durable marker, exactly as written to ``recording.state.json``."""

    phase: RecordingPhase
    owner_id: str
    pid: int
    started_ms: int
    heartbeat_ms: int
    clean_close: bool
    interrupted_at_ms: int | None = None
    interrupted_records: tuple[str, ...] = ()
    interrupted_count: int = 0
    tail_repaired: bool = False
    scan_truncated: bool = False

    @property
    def label(self) -> str:
        """The three values the agent may see; never a phase name."""
        if self.phase is RecordingPhase.DEGRADED:
            return DEGRADED
        if self.phase is RecordingPhase.CRASHED or self.phase is RecordingPhase.RECOVERED:
            return INTERRUPTED
        return ON

    @property
    def writable(self) -> bool:
        """Only a process that holds the durable lock may write the segment."""
        return self.phase is not RecordingPhase.DEGRADED

    @property
    def interrupted(self) -> bool:
        return self.phase is RecordingPhase.CRASHED or self.phase is RecordingPhase.RECOVERED

    def to_dict(self) -> dict[str, object]:
        return {
            "phase": self.phase.value,
            "owner_id": self.owner_id,
            "pid": self.pid,
            "started_ms": self.started_ms,
            "heartbeat_ms": self.heartbeat_ms,
            "clean_close": self.clean_close,
            "interrupted_at_ms": self.interrupted_at_ms,
            "interrupted_records": list(self.interrupted_records),
            "interrupted_count": self.interrupted_count,
            "tail_repaired": self.tail_repaired,
            "scan_truncated": self.scan_truncated,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, object]) -> RecordingState | None:
        """Strict reader: a marker we cannot fully trust is ``None`` (fail-safe).

        Each field group is one small parser, so a new marker field adds one
        validator instead of growing a single 24-branch function (A11).
        """
        phase = _phase(raw)
        if phase is None:
            return None
        identity = _identity(raw)
        if identity is None:
            return None
        interrupted = _interrupted_at(raw)
        if isinstance(interrupted, _Invalid):
            return None
        facts = _facts(raw)
        if facts is None:
            return None
        owner, pid, started, heartbeat, clean = identity
        records, count, repaired, scanned = facts
        return cls(
            phase=phase,
            owner_id=owner,
            pid=pid,
            started_ms=started,
            heartbeat_ms=heartbeat,
            clean_close=clean,
            interrupted_at_ms=interrupted,
            interrupted_records=records,
            interrupted_count=count,
            tail_repaired=repaired,
            scan_truncated=scanned,
        )


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    """What one startup recovery observed; the T-903 oracle reads these facts."""

    state: RecordingState
    lock_acquired: bool
    previous_owner_id: str | None
    tail_repaired: bool
    scan_truncated: bool
    repaired_bytes: int

    @property
    def label(self) -> str:
        return self.state.label

    @property
    def interrupted(self) -> bool:
        return self.state.interrupted

    @property
    def interrupted_records(self) -> tuple[str, ...]:
        return self.state.interrupted_records

    @property
    def interrupted_count(self) -> int:
        return self.state.interrupted_count

    @property
    def interrupted_at_ms(self) -> int | None:
        return self.state.interrupted_at_ms


class _Invalid:
    """Sentinel: this marker field is present but not trustworthy."""


_INVALID = _Invalid()


def _phase(raw: Mapping[str, object]) -> RecordingPhase | None:
    value = raw.get("phase")
    if not isinstance(value, str):
        return None
    try:
        return RecordingPhase(value)
    except ValueError:
        return None


def _identity(raw: Mapping[str, object]) -> tuple[str, int, int, int, bool] | None:
    owner = raw.get("owner_id")
    pid = _integer(raw, "pid")
    started = _integer(raw, "started_ms")
    heartbeat = _integer(raw, "heartbeat_ms")
    clean = raw.get("clean_close")
    if not isinstance(owner, str) or not owner.strip():
        return None
    if pid is None or pid < 1 or started is None or heartbeat is None:
        return None
    if not isinstance(clean, bool):
        return None
    return owner, pid, started, heartbeat, clean


def _interrupted_at(raw: Mapping[str, object]) -> int | None | _Invalid:
    value = raw.get("interrupted_at_ms")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return _INVALID
    return value


def _facts(raw: Mapping[str, object]) -> tuple[tuple[str, ...], int, bool, bool] | None:
    records = _records(raw)
    count = _integer(raw, "interrupted_count", default=0)
    repaired = _flag(raw, "tail_repaired")
    scanned = _flag(raw, "scan_truncated")
    if records is None or count is None or count < 0 or repaired is None or scanned is None:
        return None
    return records, count, repaired, scanned


def _integer(raw: Mapping[str, object], key: str, *, default: int | None = None) -> int | None:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _flag(raw: Mapping[str, object], key: str) -> bool | None:
    value = raw.get(key, False)
    return value if isinstance(value, bool) else None


def _records(raw: Mapping[str, object]) -> tuple[str, ...] | None:
    value = raw.get("interrupted_records", ())
    if not isinstance(value, list | tuple):
        return None
    found: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item:
            return None
        found.append(item)
    return tuple(found)


def bound_interrupted(
    slices: Mapping[str, tuple[str, ...]], *, ids_max: int
) -> tuple[tuple[str, ...], int]:
    """Sorted ids for the wire plus the exact total count (never a silent drop)."""
    ordered = sorted(
        (session_id, record_id) for session_id, ids in slices.items() for record_id in ids
    )
    return tuple(record_id for _session, record_id in ordered[:ids_max]), len(ordered)


def in_flight_slices(lines: Iterable[bytes]) -> dict[str, tuple[str, ...]]:
    """Replay complete NDJSON lines: last-wins per request id, in-flight only.

    A line that is not a JSON object, or that carries no usable
    ``session_id``/``request_id``, is skipped: an incomplete record is absent,
    never synthesized as a failure (ADR 0069).
    """
    last: dict[tuple[str, str], bool] = {}
    for line in lines:
        parsed = _object(line)
        if parsed is None:
            continue
        session = parsed.get("session_id")
        record = parsed.get("request_id")
        if not isinstance(session, str) or not session or not isinstance(record, str) or not record:
            continue
        last[(session, record)] = parsed.get("status") is None and not parsed.get("failed")
    slices: dict[str, list[str]] = {}
    for (session, record), open_record in last.items():
        if open_record:
            slices.setdefault(session, []).append(record)
    return {session: tuple(sorted(records)) for session, records in slices.items()}


def _object(line: bytes) -> dict[str, object] | None:
    try:
        parsed = json.loads(line)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


__all__ = [
    "DEGRADED",
    "INTERRUPTED",
    "ON",
    "RecordingPhase",
    "RecordingState",
    "RecoveryReport",
    "bound_interrupted",
    "check_ids_max",
    "check_scan_bytes",
    "in_flight_slices",
]
