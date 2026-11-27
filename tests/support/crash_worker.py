"""Crash worker — a real second interpreter that dies with the lock held.

``tests/integration/test_m4_recording_crash.py`` spawns this file in its own
process, waits for ``READY`` (the first complete NDJSON line is already on
disk), then kills it with ``Popen.kill``. Nothing here fakes a crash: the OS
drops the lock and the marker still says ``clean_close=false``, which is exactly
the state the parent's supervisor has to recover from.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from pagehand.adapters.fs.recording_state import FsRecordingSupervisor
from pagehand.adapters.memory.network import InMemoryNetworkRecorder
from pagehand.adapters.system.clock import SystemClock
from pagehand.application.recording import RecordingMachine
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.network import NetworkRecord


def main() -> int:
    root = Path(sys.argv[1])
    session_id = sys.argv[2]
    request_id = sys.argv[3]
    clock = SystemClock()
    machine = RecordingMachine(owner_id="crash_worker", pid=os.getpid())
    supervisor = FsRecordingSupervisor(root, clock=clock, lifecycle=machine, pid=os.getpid())
    supervisor.recover()
    supervisor.claim()
    recorder = InMemoryNetworkRecorder(
        bounds=NetworkBounds(),
        record_to_disk=True,
        disk_root=root,
        clock=clock,
        recording=supervisor,
    )
    recorder.record(
        session_id,
        NetworkRecord(
            request_id=request_id,
            tab_id="tab_crash",
            navigation_id="nav_1",
            method="GET",
            url="https://app.test/crash",
            final_url="https://app.test/crash",
            resource_type="xhr",
        ),
        seq=1,
    )
    print("READY", flush=True)
    while True:
        time.sleep(1)


if __name__ == "__main__":
    raise SystemExit(main())
