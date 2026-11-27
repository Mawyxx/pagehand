"""M4 recording crash recovery — a real killed child, not an injected state.

Locked slice: ``design/TDD-LOCK-M4.md`` section J (T-961, T-966, T-967). The
child writes one request-start line in its own interpreter, prints READY and is
killed with ``Popen.kill``; the parent then builds a new supervisor on the same
disk root. Process-crash safety only: the OS survives, the process does not
(ADR 0069).
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from pagehand.adapters.memory.network import InMemoryNetworkRecorder
from pagehand.application.network import NetworkService
from pagehand.application.session import SessionRegistry
from pagehand.composition import build_app
from pagehand.config import load_config
from pagehand.domain.bounds import NetworkBounds
from pagehand.domain.network import NetworkRecord
from pagehand.interfaces.mcp.aux_tools import meta_payload
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator
from tests.support.recording import (
    SEGMENT_NAME,
    load_marker,
    record_line,
    segment_lines,
    supervisor,
    write_marker,
    write_segment,
)

WORKER = Path(__file__).resolve().parents[1] / "support" / "crash_worker.py"


def _read_ready(process: subprocess.Popen[str], timeout: float = 30.0) -> str:
    """Read the child's READY line without ever blocking the suite forever."""
    stream = process.stdout
    assert stream is not None
    box: list[str] = []
    reader = threading.Thread(target=lambda: box.append(stream.readline()), daemon=True)
    reader.start()
    reader.join(timeout)
    if not box:
        process.kill()
        process.wait(timeout=10)
        stderr = process.stderr.read() if process.stderr is not None else ""
        raise AssertionError(f"crash worker never reported READY: {stderr[-800:]}")
    return box[0]


def _kill_child(root: Path, session_id: str, request_id: str) -> None:
    process = subprocess.Popen(
        [sys.executable, str(WORKER), str(root), session_id, request_id],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        ready = _read_ready(process)
        assert ready.strip() == "READY"
    finally:
        process.kill()
        process.wait(timeout=10)


def _session_registry() -> SessionRegistry:
    clock = FakeClock()
    return SessionRegistry(FakeBrowserDriver(FakePage()), clock, SeqIdGenerator())


# --------------------------------------------------------------------------- T-961
async def test_t961_killed_child_is_reported_interrupted_by_the_parent(
    tmp_path: Path,
) -> None:
    _kill_child(tmp_path, "s_crash", "req_crash")

    sup = supervisor(tmp_path, owner_id="parent")
    report = sup.recover()

    assert report.lock_acquired is True
    assert report.label == "interrupted"
    assert report.state.clean_close is False
    assert report.interrupted_records == ("req_crash",)
    assert report.interrupted_count == 1
    assert report.interrupted_at_ms is not None and report.interrupted_at_ms > 0
    assert report.previous_owner_id == "crash_worker"
    assert report.tail_repaired is False
    lines = segment_lines(tmp_path)
    assert lines, "the killed child's line must survive"
    assert (tmp_path / SEGMENT_NAME).read_bytes().endswith(b"\n")
    for line in lines:
        parsed = json.loads(line)
        assert parsed["request_id"] == "req_crash"
        assert parsed["session_id"] == "s_crash"
        assert parsed["status"] is None

    sup.claim()
    sessions = _session_registry()
    session = await sessions.open(profile_id="default")
    recorder = InMemoryNetworkRecorder(
        bounds=NetworkBounds(),
        record_to_disk=True,
        disk_root=tmp_path,
        recording=sup,
    )
    service = NetworkService(recorder, sessions, recording=sup)
    stats = service.stats(session.session_id)
    assert stats["recording"] == "interrupted"
    assert stats["interrupted_records"] == ["req_crash"]
    assert stats["interrupted_at_ms"] == report.interrupted_at_ms
    assert stats["recording_owner"] == "parent"
    assert stats["recovery"] == {"tail_repaired": False, "scan_truncated": False}
    sup.release(clean=True)


# --------------------------------------------------------------------------- T-966
async def test_t966_health_after_crash_reports_the_interrupted_fact(
    tmp_path: Path,
) -> None:
    _kill_child(tmp_path, "s_crash", "req_health")
    sup = supervisor(tmp_path, owner_id="parent")
    report = sup.recover()
    sup.claim()
    sessions = _session_registry()  # no live session: the crash outlived it
    recorder = InMemoryNetworkRecorder(
        bounds=NetworkBounds(),
        record_to_disk=True,
        disk_root=tmp_path,
        recording=sup,
    )
    service = NetworkService(recorder, sessions, recording=sup)
    app = SimpleNamespace(sessions=sessions, network=service)

    health = meta_payload(app, {"mode": "health"})

    network = health["network"]
    assert isinstance(network, dict)
    assert network["sessions"] == 0
    assert network["recording"] == "interrupted"
    assert network["interrupted_records"] == ["req_health"]
    assert network["interrupted_at_ms"] == report.interrupted_at_ms
    assert network["recovery"] == {"tail_repaired": False, "scan_truncated": False}
    assert "url" not in network and "body" not in network
    sup.release(clean=True)


# --------------------------------------------------------------------------- T-967
async def test_t967_durable_config_off_and_on_controls_the_supervisor(
    tmp_path: Path,
) -> None:
    off = load_config({"PAGEHAND_NETWORK_RECORD_TO_DISK": "false"})
    on = replace(
        off,
        network_record_to_disk=True,
        artifact_root=tmp_path / "artifacts",
        network_recovery_scan_max_bytes=1 << 16,
        network_interrupted_ids_max=5,
    )

    closed = await build_app(off)
    try:
        assert closed.recording is None
        assert not (off.artifact_root / "network" / "recording.state.json").exists()
    finally:
        await closed.close()

    first = await build_app(on)
    try:
        assert first.recording is not None
        state = load_marker(on.artifact_root / "network")
        assert state["clean_close"] is False
        assert first.network.stats  # wired through the same service
        assert first.recording.status().label == "on"
        assert first.recording.status().owner_id.startswith("rec_")
    finally:
        await first.close()

    assert load_marker(on.artifact_root / "network")["clean_close"] is True
    second = await build_app(on)
    try:
        assert second.recording is not None
        assert second.recording.recover().interrupted is False
        assert second.recording.status().label == "on"
    finally:
        await second.close()


# ------------------------------------------------------- ADR 0069 extra oracles
async def test_clear_disk_recomputes_the_reported_interrupted_records(
    tmp_path: Path,
) -> None:
    write_marker(tmp_path, clean_close=False)
    write_segment(tmp_path, [record_line("req_old", session_id="s_old")])
    sup = supervisor(tmp_path, owner_id="parent")
    assert sup.recover().interrupted_records == ("req_old",)
    sup.claim()
    sessions = _session_registry()
    session = await sessions.open(profile_id="default")
    recorder = InMemoryNetworkRecorder(
        bounds=NetworkBounds(),
        record_to_disk=True,
        disk_root=tmp_path,
        recording=sup,
    )
    service = NetworkService(recorder, sessions, recording=sup)
    recorder.record(
        session.session_id,
        NetworkRecord(
            request_id="req_new",
            tab_id=session.tab_id,
            method="GET",
            url="https://app.test/new",
            final_url="https://app.test/new",
            resource_type="xhr",
        ),
        seq=1,
    )
    assert sup.recount(session.session_id) == 1
    assert sup.status().interrupted_count == 2

    cleared = service.clear(session.session_id, disk=True)

    assert cleared["cleared"] == 1
    assert cleared["disk_removed"] == 1
    stats = service.stats(session.session_id)
    assert stats["interrupted_records"] == ["req_old"]
    assert sup.status().interrupted_count == 1
    assert b"req_new" not in (tmp_path / SEGMENT_NAME).read_bytes()
    assert load_marker(tmp_path)["interrupted_count"] == 1
    sup.release(clean=True)


async def test_retention_sweep_refuses_a_live_writer_segment(tmp_path: Path) -> None:
    write_marker(tmp_path, clean_close=False)
    write_segment(tmp_path, [record_line("req_live")])
    live = supervisor(tmp_path, owner_id="live")
    live.recover()
    live.claim()
    other = supervisor(tmp_path, owner_id="other")
    assert other.recover().label == "degraded"

    degraded = InMemoryNetworkRecorder(record_to_disk=True, disk_root=tmp_path, recording=other)
    refused = degraded.purge_disk(older_than_ms=0, now_ms=10**13)
    assert refused.removed == 0
    assert degraded.clear_disk("s_crash").removed == 0
    assert (tmp_path / SEGMENT_NAME).exists()

    writable = InMemoryNetworkRecorder(record_to_disk=True, disk_root=tmp_path, recording=live)
    assert writable.purge_disk(older_than_ms=0, now_ms=10**13).removed == 1
    assert not (tmp_path / SEGMENT_NAME).exists()
    live.release(clean=True)
