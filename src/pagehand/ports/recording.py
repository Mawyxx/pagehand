"""Recording supervision ports — the durable lifecycle contracts (ADR 0069).

``RecordingSupervisor`` is the outbound port the network slice calls: it owns the
process-lifetime OS lock, the atomic marker and the bounded recovery scan.
``RecordingLifecycle`` is the pure state machine the filesystem adapter drives;
it lives here so an adapter may depend on the abstraction without importing
application code (K1).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from pagehand.domain.recording import RecordingState, RecoveryReport


class RecordingLifecycle(Protocol):
    """The pure lifecycle a supervisor adapter drives; no I/O, no clock."""

    @property
    def state(self) -> RecordingState: ...

    def begin(
        self,
        *,
        lock_held_elsewhere: bool,
        marker: RecordingState | None,
        marker_present: bool,
        now_ms: int,
    ) -> RecordingState: ...

    def attach_recovery(
        self,
        *,
        slices: Mapping[str, tuple[str, ...]],
        tail_repaired: bool,
        scan_truncated: bool,
    ) -> RecordingState: ...

    def replace_slices(self, slices: Mapping[str, tuple[str, ...]]) -> RecordingState: ...

    def claim(self, *, now_ms: int) -> RecordingState: ...

    def heartbeat(self, *, now_ms: int) -> RecordingState: ...

    def release(self, *, clean: bool, now_ms: int) -> RecordingState: ...


class RecordingSupervisor(Protocol):
    """One durable recording owner per disk root, held for the process lifetime."""

    def recover(self) -> RecoveryReport: ...

    def claim(self) -> RecordingState: ...

    def heartbeat(self) -> None: ...

    def release(self, clean: bool) -> None: ...

    def status(self) -> RecordingState: ...

    def recount(self, session_id: str) -> int: ...


__all__ = ["RecordingLifecycle", "RecordingSupervisor"]
