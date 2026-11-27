"""Recording-supervision composition — one OS lock per process (ADR 0069).

Its own composition-root module so `_network_service` stays under the file-size
law and the adapter construction stays visible to `live-surface-gate`.
"""

from __future__ import annotations

import os

from pagehand.adapters.fs.recording_state import FsRecordingSupervisor
from pagehand.application.recording import RecordingMachine
from pagehand.config import Config
from pagehand.ports.clock import Clock
from pagehand.ports.ids import IdGenerator
from pagehand.ports.recording import RecordingSupervisor


def recording_supervisor(
    config: Config, ids: IdGenerator, clock: Clock
) -> RecordingSupervisor | None:
    """Recover the durable root and claim it; ``None`` when disk recording is off."""
    if not config.network_record_to_disk:
        return None
    machine = RecordingMachine(
        owner_id=ids.recording(),
        pid=os.getpid(),
        interrupted_ids_max=config.network_interrupted_ids_max,
    )
    supervisor = FsRecordingSupervisor(
        config.artifact_root / "network",
        clock=clock,
        lifecycle=machine,
        recovery_scan_max_bytes=config.network_recovery_scan_max_bytes,
        interrupted_ids_max=config.network_interrupted_ids_max,
    )
    supervisor.recover()
    supervisor.claim()
    return supervisor


__all__ = ["recording_supervisor"]
