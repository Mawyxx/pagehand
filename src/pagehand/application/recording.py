"""Pure recording lifecycle — legal transitions and the recovery decision.

The filesystem adapter owns the OS lock, the atomic marker and the bounded tail
scan; this module owns *what phase comes next*, so the lifecycle is testable
without a filesystem (ADR 0069, B06). No clock and no I/O here: every method
takes ``now_ms`` from the caller.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from types import MappingProxyType

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.recording import (
    RecordingPhase,
    RecordingState,
    bound_interrupted,
    check_ids_max,
)

_TRANSITIONS: Mapping[RecordingPhase, frozenset[RecordingPhase]] = MappingProxyType(
    {
        RecordingPhase.CLEAN_START: frozenset({RecordingPhase.RUNNING, RecordingPhase.DEGRADED}),
        RecordingPhase.RUNNING: frozenset(
            {RecordingPhase.CLEAN_START, RecordingPhase.CRASHED, RecordingPhase.DEGRADED}
        ),
        RecordingPhase.CRASHED: frozenset({RecordingPhase.RECOVERED, RecordingPhase.DEGRADED}),
        RecordingPhase.RECOVERED: frozenset(
            {RecordingPhase.CLEAN_START, RecordingPhase.CRASHED, RecordingPhase.DEGRADED}
        ),
        RecordingPhase.DEGRADED: frozenset(),
    }
)


def legal_transitions(phase: RecordingPhase) -> frozenset[RecordingPhase]:
    return _TRANSITIONS[phase]


def can_transition(current: RecordingPhase, target: RecordingPhase) -> bool:
    """A same-phase refresh is not an edge; every real edge must be declared."""
    return target is current or target in _TRANSITIONS[current]


def next_phase(current: RecordingPhase, target: RecordingPhase) -> RecordingPhase:
    """The one gate for phase changes; an illegal jump fails closed (B06)."""
    if target is current:
        return current
    if target not in _TRANSITIONS[current]:
        raise PageHandError(
            ErrorCode.RECORDING_STATE_INVALID,
            "illegal recording transition",
            details={"from": current.value, "to": target.value},
        )
    return target


class RecordingMachine:
    """Builds the next :class:`RecordingState`; the adapter persists it."""

    def __init__(self, *, owner_id: str, pid: int, interrupted_ids_max: int = 100) -> None:
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise PageHandError(
                ErrorCode.CONFIG_INVALID,
                "recording owner_id must be a non-empty string",
                details={"param": "owner_id"},
            )
        if isinstance(pid, bool) or not isinstance(pid, int) or pid < 1:
            raise PageHandError(
                ErrorCode.CONFIG_INVALID,
                "recording pid must be a positive integer",
                details={"param": "pid", "min": 1},
            )
        self._owner_id = owner_id
        self._pid = pid
        self._ids_max = check_ids_max(interrupted_ids_max)
        self._slices: dict[str, tuple[str, ...]] = {}
        self._state = self._fresh(RecordingPhase.CLEAN_START, now_ms=0)

    @property
    def state(self) -> RecordingState:
        return self._state

    def begin(
        self,
        *,
        lock_held_elsewhere: bool,
        marker: RecordingState | None,
        marker_present: bool,
        now_ms: int,
    ) -> RecordingState:
        """Startup decision: degraded, recovered (previous run died) or fresh."""
        if lock_held_elsewhere:
            owner = marker.owner_id if marker is not None else self._owner_id
            self._state = self._fresh(RecordingPhase.DEGRADED, now_ms=now_ms, owner_id=owner)
            return self._state
        if marker_present and (marker is None or not marker.clean_close):
            crashed = self._fresh(RecordingPhase.CRASHED, now_ms=now_ms)
            interrupted_at = now_ms if marker is None else _last_alive(marker, now_ms)
            self._state = replace(
                crashed,
                phase=next_phase(RecordingPhase.CRASHED, RecordingPhase.RECOVERED),
                interrupted_at_ms=interrupted_at,
            )
            return self._state
        self._state = self._fresh(RecordingPhase.CLEAN_START, now_ms=now_ms)
        return self._state

    def attach_recovery(
        self,
        *,
        slices: Mapping[str, tuple[str, ...]],
        tail_repaired: bool,
        scan_truncated: bool,
    ) -> RecordingState:
        """Add the bounded tail facts to a recovered state (one marker write)."""
        if not self._state.interrupted:
            raise PageHandError(
                ErrorCode.RECORDING_STATE_INVALID,
                "recovery facts require a recovered phase",
                details={"phase": self._state.phase.value},
            )
        self._slices = dict(slices)
        records, count = bound_interrupted(self._slices, ids_max=self._ids_max)
        self._state = replace(
            self._state,
            interrupted_records=records,
            interrupted_count=count,
            tail_repaired=tail_repaired,
            scan_truncated=scan_truncated,
        )
        return self._state

    def replace_slices(self, slices: Mapping[str, tuple[str, ...]]) -> RecordingState:
        """Recount the reported in-flight ids after a segment clear (A14)."""
        self._slices = dict(slices)
        records, count = bound_interrupted(self._slices, ids_max=self._ids_max)
        self._state = replace(self._state, interrupted_records=records, interrupted_count=count)
        return self._state

    def claim(self, *, now_ms: int) -> RecordingState:
        """The process holds the lock: fresh -> running; recovered stays recovered."""
        if self._state.phase is RecordingPhase.DEGRADED:
            return self._state
        phase: RecordingPhase = self._state.phase
        if phase is RecordingPhase.CLEAN_START:
            phase = next_phase(phase, RecordingPhase.RUNNING)
        self._state = replace(self._state, phase=phase, heartbeat_ms=now_ms)
        return self._state

    def heartbeat(self, *, now_ms: int) -> RecordingState:
        if self._state.phase is RecordingPhase.DEGRADED:
            return self._state
        self._state = replace(self._state, heartbeat_ms=now_ms)
        return self._state

    def release(self, *, clean: bool, now_ms: int) -> RecordingState:
        """Close once: a clean stop erases the interruption fact, an unclean one keeps it."""
        if self._state.phase is RecordingPhase.DEGRADED:
            return self._state
        target = RecordingPhase.CLEAN_START if clean else RecordingPhase.CRASHED
        phase = next_phase(self._state.phase, target)
        if clean:
            self._slices = {}
            self._state = replace(
                self._state,
                phase=phase,
                heartbeat_ms=now_ms,
                clean_close=True,
                interrupted_at_ms=None,
                interrupted_records=(),
                interrupted_count=0,
            )
            return self._state
        self._state = replace(self._state, phase=phase, heartbeat_ms=now_ms, clean_close=False)
        return self._state

    def _fresh(
        self, phase: RecordingPhase, *, now_ms: int, owner_id: str | None = None
    ) -> RecordingState:
        return RecordingState(
            phase=phase,
            owner_id=owner_id if owner_id is not None else self._owner_id,
            pid=self._pid,
            started_ms=now_ms,
            heartbeat_ms=now_ms,
            clean_close=False,
        )


def _last_alive(marker: RecordingState, now_ms: int) -> int:
    """The last liveness fact of the dead owner; the crash timestamp we report."""
    for candidate in (marker.heartbeat_ms, marker.started_ms):
        if candidate > 0:
            return candidate
    return now_ms


__all__ = [
    "RecordingMachine",
    "can_transition",
    "legal_transitions",
    "next_phase",
]
