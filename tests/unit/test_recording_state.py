"""Recording supervision — the durable lifecycle, torn tails and degradation.

Locked slice: ``design/TDD-LOCK-M4.md`` section J (T-962…T-965) plus the
transition/parser/recount depth entries. The suite drives the production
adapter and the pure machine; no test injects a recording state.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pagehand.adapters.fs.recording_state import STATE_NAME
from pagehand.adapters.memory.network import InMemoryNetworkRecorder
from pagehand.application.recording import (
    RecordingMachine,
    can_transition,
    legal_transitions,
    next_phase,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.recording import (
    RecordingPhase,
    RecordingState,
    bound_interrupted,
    check_ids_max,
    check_scan_bytes,
    in_flight_slices,
)
from tests.fakes.clock import FakeClock
from tests.fakes.network import make_record
from tests.support.recording import (
    SEGMENT_NAME,
    append_raw,
    load_marker,
    marker,
    record_line,
    segment_lines,
    supervisor,
    write_marker,
    write_segment,
)

_LEGAL = {
    (RecordingPhase.CLEAN_START, RecordingPhase.RUNNING),
    (RecordingPhase.CLEAN_START, RecordingPhase.DEGRADED),
    (RecordingPhase.RUNNING, RecordingPhase.CLEAN_START),
    (RecordingPhase.RUNNING, RecordingPhase.CRASHED),
    (RecordingPhase.RUNNING, RecordingPhase.DEGRADED),
    (RecordingPhase.CRASHED, RecordingPhase.RECOVERED),
    (RecordingPhase.CRASHED, RecordingPhase.DEGRADED),
    (RecordingPhase.RECOVERED, RecordingPhase.CLEAN_START),
    (RecordingPhase.RECOVERED, RecordingPhase.CRASHED),
    (RecordingPhase.RECOVERED, RecordingPhase.DEGRADED),
}


def _segment_size(root: Path) -> int:
    path = root / SEGMENT_NAME
    return path.stat().st_size if path.exists() else 0


# --------------------------------------------------------------------------- FSM
def test_transitions_follow_the_declared_graph_and_illegal_jumps_fail() -> None:
    for source in RecordingPhase:
        for target in RecordingPhase:
            declared = target is source or (source, target) in _LEGAL
            assert can_transition(source, target) is declared
            if declared:
                assert next_phase(source, target) is target
            else:
                with pytest.raises(PageHandError) as error:
                    next_phase(source, target)
                assert error.value.code is ErrorCode.RECORDING_STATE_INVALID
                assert error.value.details == {"from": source.value, "to": target.value}
    assert legal_transitions(RecordingPhase.DEGRADED) == frozenset()
    assert legal_transitions(RecordingPhase.CRASHED) == frozenset(
        {RecordingPhase.RECOVERED, RecordingPhase.DEGRADED}
    )


@pytest.mark.parametrize(
    ("phase", "label", "writable", "interrupted"),
    [
        (RecordingPhase.CLEAN_START, "on", True, False),
        (RecordingPhase.RUNNING, "on", True, False),
        (RecordingPhase.CRASHED, "interrupted", True, True),
        (RecordingPhase.RECOVERED, "interrupted", True, True),
        (RecordingPhase.DEGRADED, "degraded", False, False),
    ],
)
def test_phase_names_never_leak_a_state_name(
    phase: RecordingPhase, label: str, writable: bool, interrupted: bool
) -> None:
    state = RecordingState(
        phase=phase, owner_id="o", pid=1, started_ms=1, heartbeat_ms=2, clean_close=False
    )
    assert (state.label, state.writable, state.interrupted) == (label, writable, interrupted)


def test_machine_begin_reads_the_previous_marker() -> None:
    machine = RecordingMachine(owner_id="me", pid=7)
    fresh = machine.begin(lock_held_elsewhere=False, marker=None, marker_present=False, now_ms=500)
    assert fresh.phase is RecordingPhase.CLEAN_START
    assert (fresh.owner_id, fresh.pid, fresh.started_ms) == ("me", 7, 500)

    clean = machine.begin(
        lock_held_elsewhere=False,
        marker=marker(clean_close=True, heartbeat_ms=4_000),
        marker_present=True,
        now_ms=600,
    )
    assert clean.phase is RecordingPhase.CLEAN_START

    crashed = machine.begin(
        lock_held_elsewhere=False,
        marker=marker(clean_close=False, heartbeat_ms=4_000),
        marker_present=True,
        now_ms=700,
    )
    assert crashed.phase is RecordingPhase.RECOVERED
    assert crashed.interrupted_at_ms == 4_000
    assert crashed.label == "interrupted"

    corrupt = machine.begin(lock_held_elsewhere=False, marker=None, marker_present=True, now_ms=800)
    assert corrupt.phase is RecordingPhase.RECOVERED
    assert corrupt.interrupted_at_ms == 800

    degraded = machine.begin(
        lock_held_elsewhere=True,
        marker=marker(owner_id="live_writer"),
        marker_present=True,
        now_ms=900,
    )
    assert degraded.phase is RecordingPhase.DEGRADED
    assert degraded.owner_id == "live_writer"
    assert degraded.writable is False


def test_machine_crash_timestamp_falls_back_to_started_then_now() -> None:
    machine = RecordingMachine(owner_id="me", pid=7)
    started_only = machine.begin(
        lock_held_elsewhere=False,
        marker=marker(clean_close=False, started_ms=3_000, heartbeat_ms=0),
        marker_present=True,
        now_ms=900,
    )
    assert started_only.interrupted_at_ms == 3_000
    nothing = machine.begin(
        lock_held_elsewhere=False,
        marker=marker(clean_close=False, started_ms=0, heartbeat_ms=0),
        marker_present=True,
        now_ms=901,
    )
    assert nothing.interrupted_at_ms == 901


def test_machine_claim_heartbeat_and_release_edges() -> None:
    machine = RecordingMachine(owner_id="me", pid=7)
    machine.begin(lock_held_elsewhere=False, marker=None, marker_present=False, now_ms=100)
    running = machine.claim(now_ms=110)
    assert running.phase is RecordingPhase.RUNNING
    assert running.heartbeat_ms == 110
    assert machine.heartbeat(now_ms=120).heartbeat_ms == 120

    stopped = machine.release(clean=True, now_ms=130)
    assert stopped.phase is RecordingPhase.CLEAN_START
    assert stopped.clean_close is True
    assert stopped.interrupted_records == ()

    machine.begin(
        lock_held_elsewhere=False,
        marker=marker(clean_close=False),
        marker_present=True,
        now_ms=140,
    )
    assert machine.attach_recovery(
        slices={"s_a": ("req_1",)}, tail_repaired=True, scan_truncated=False
    ).interrupted_records == ("req_1",)
    claimed = machine.claim(now_ms=150)
    assert claimed.phase is RecordingPhase.RECOVERED
    unclean = machine.release(clean=False, now_ms=160)
    assert unclean.phase is RecordingPhase.CRASHED
    assert unclean.clean_close is False


def test_machine_degraded_is_terminal_for_this_process() -> None:
    machine = RecordingMachine(owner_id="me", pid=7)
    state = machine.begin(lock_held_elsewhere=True, marker=None, marker_present=False, now_ms=10)
    assert machine.claim(now_ms=11) == state
    assert machine.heartbeat(now_ms=12) == state
    assert machine.release(clean=True, now_ms=13) == state


def test_machine_refuses_recovery_facts_without_a_recovered_phase() -> None:
    machine = RecordingMachine(owner_id="me", pid=7)
    machine.begin(lock_held_elsewhere=True, marker=None, marker_present=False, now_ms=10)
    with pytest.raises(PageHandError) as error:
        machine.attach_recovery(slices={}, tail_repaired=False, scan_truncated=False)
    assert error.value.code is ErrorCode.RECORDING_STATE_INVALID
    assert error.value.details["phase"] == "degraded"


def test_machine_validates_its_identity() -> None:
    with pytest.raises(PageHandError) as owner:
        RecordingMachine(owner_id="  ", pid=1)
    assert owner.value.code is ErrorCode.CONFIG_INVALID
    with pytest.raises(PageHandError) as pid_zero:
        RecordingMachine(owner_id="me", pid=0)
    assert pid_zero.value.code is ErrorCode.CONFIG_INVALID
    with pytest.raises(PageHandError) as pid_bool:
        RecordingMachine(owner_id="me", pid=True)  # type: ignore[arg-type]
    assert pid_bool.value.code is ErrorCode.CONFIG_INVALID


# ------------------------------------------------------------------- marker parse
def test_marker_round_trips_through_the_wire_shape() -> None:
    original = marker(
        interrupted_at_ms=2_000,
        interrupted_records=("req_1", "req_2"),
        interrupted_count=2,
        tail_repaired=True,
        scan_truncated=True,
    )
    assert RecordingState.from_dict(original.to_dict()) == original


def _valid_marker() -> dict[str, object]:
    return marker().to_dict()


@pytest.mark.parametrize(
    "mutate",
    [
        lambda raw: raw.pop("phase"),
        lambda raw: raw.update(phase="bogus"),
        lambda raw: raw.update(owner_id=""),
        lambda raw: raw.update(owner_id=3),
        lambda raw: raw.update(pid=0),
        lambda raw: raw.update(pid=True),
        lambda raw: raw.update(started_ms="1"),
        lambda raw: raw.update(heartbeat_ms=None),
        lambda raw: raw.update(clean_close="yes"),
        lambda raw: raw.update(interrupted_at_ms=-1),
        lambda raw: raw.update(interrupted_at_ms="x"),
        lambda raw: raw.update(interrupted_records="req_1"),
        lambda raw: raw.update(interrupted_records=[1]),
        lambda raw: raw.update(interrupted_count=-1),
        lambda raw: raw.update(interrupted_count="x"),
        lambda raw: raw.update(tail_repaired="yes"),
        lambda raw: raw.update(scan_truncated=1),
    ],
)
def test_untrusted_marker_values_are_rejected(mutate: object) -> None:
    raw = _valid_marker()
    mutate(raw)  # type: ignore[operator]
    assert RecordingState.from_dict(raw) is None


def test_invalid_recovery_bounds_are_named() -> None:
    with pytest.raises(PageHandError) as scan:
        check_scan_bytes(0)
    assert scan.value.code is ErrorCode.CONFIG_INVALID
    assert scan.value.details["param"] == "recovery_scan_max_bytes"
    with pytest.raises(PageHandError) as ids:
        check_ids_max(0)
    assert ids.value.code is ErrorCode.CONFIG_INVALID
    with pytest.raises(PageHandError):
        supervisor(Path("unused"), recovery_scan_max_bytes=0)
    with pytest.raises(PageHandError):
        supervisor(Path("unused"), interrupted_ids_max=0)


def test_ndjson_replay_is_last_wins_and_skips_incomplete_lines() -> None:
    lines = [
        json.dumps(record_line("req_1", session_id="s_a")).encode(),
        json.dumps(record_line("req_1", session_id="s_a", status=200)).encode(),
        json.dumps(record_line("req_2", session_id="s_a")).encode(),
        b'{"request_id":"req_torn","session_id":"s_a"',
        b"not json",
        b"[1, 2]",
        json.dumps({"request_id": "req_no_session", "status": None}).encode(),
        json.dumps(record_line("req_3", session_id="s_b")).encode(),
    ]
    slices = in_flight_slices(lines)
    assert slices == {"s_a": ("req_2",), "s_b": ("req_3",)}


def test_bounded_ids_keep_the_exact_count() -> None:
    records, count = bound_interrupted({"s_a": ("req_2", "req_1")}, ids_max=1)
    assert records == ("req_1",)
    assert count == 2
    assert bound_interrupted({}, ids_max=5) == ((), 0)


# ------------------------------------------------------------------ T-962 tail
def test_t962_torn_tail_is_repaired_to_the_last_newline(tmp_path: Path) -> None:
    write_marker(tmp_path, clean_close=False, owner_id="prev", heartbeat_ms=5_000)
    write_segment(tmp_path, [record_line("req_keep")])
    append_raw(tmp_path, b'{"request_id":"req_torn","session_id":"s_crash","status":null,')

    report = supervisor(tmp_path).recover()

    assert report.label == "interrupted"
    assert report.tail_repaired is True
    assert report.repaired_bytes > 0
    assert report.interrupted_records == ("req_keep",)
    assert report.interrupted_count == 1
    assert report.interrupted_at_ms == 5_000
    assert report.previous_owner_id == "prev"
    raw = (tmp_path / SEGMENT_NAME).read_bytes()
    assert raw.endswith(b"\n")
    assert b"req_torn" not in raw
    for line in raw.splitlines():
        assert isinstance(json.loads(line), dict)


def test_unrepairable_oversized_tail_is_reported_not_guessed(tmp_path: Path) -> None:
    write_marker(tmp_path, clean_close=False)
    append_raw(tmp_path, b"x" * 400)

    report = supervisor(tmp_path, recovery_scan_max_bytes=100).recover()

    assert report.scan_truncated is True
    assert report.tail_repaired is False
    assert report.interrupted_records == ()
    assert (tmp_path / SEGMENT_NAME).read_bytes() == b"x" * 400


def test_scan_truncated_reports_a_bounded_scan(tmp_path: Path) -> None:
    write_marker(tmp_path, clean_close=False)
    stale = [record_line(f"req_old_{index}") for index in range(30)]
    write_segment(tmp_path, [*stale, record_line("req_tail")])
    size = _segment_size(tmp_path)

    report = supervisor(tmp_path, recovery_scan_max_bytes=200).recover()

    assert report.scan_truncated is True
    assert report.tail_repaired is False
    assert "req_tail" in report.interrupted_records
    assert "req_old_0" not in report.interrupted_records
    assert report.interrupted_count >= 1
    assert _segment_size(tmp_path) == size


# --------------------------------------------------------------- T-963 shutdown
def test_t963_clean_shutdown_marks_clean_close_and_next_start_is_not_interrupted(
    tmp_path: Path,
) -> None:
    first = supervisor(tmp_path, owner_id="first")
    assert first.recover().label == "on"
    first.claim()
    write_segment(tmp_path, [record_line("req_open_at_close")])
    first.release(clean=True)

    assert load_marker(tmp_path)["clean_close"] is True
    second = supervisor(tmp_path, owner_id="second")
    report = second.recover()
    assert report.interrupted is False
    assert report.label == "on"
    assert report.interrupted_records == ()
    assert report.tail_repaired is False
    assert report.scan_truncated is False
    assert report.previous_owner_id == "first"
    assert second.status().interrupted_count == 0
    second.claim()
    second.release(clean=True)


# ------------------------------------------------------- T-964 second writer
def test_t964_second_writer_is_degraded_and_writes_nothing(tmp_path: Path) -> None:
    first = supervisor(tmp_path, owner_id="first")
    first.recover()
    first.claim()
    marker_before = (tmp_path / STATE_NAME).read_bytes()

    second = supervisor(tmp_path, owner_id="second")
    report = second.recover()

    assert report.lock_acquired is False
    assert report.label == "degraded"
    assert report.state.writable is False
    assert load_marker(tmp_path)["owner_id"] == "first"
    assert (tmp_path / STATE_NAME).read_bytes() == marker_before
    assert second.claim().label == "degraded"
    second.heartbeat()
    assert (tmp_path / STATE_NAME).read_bytes() == marker_before

    recorder = InMemoryNetworkRecorder(
        record_to_disk=True,
        disk_root=tmp_path,
        clock=FakeClock(),
        recording=second,
    )
    recorder.record("s_other", make_record("req_other", tab_id="tab_other"), seq=1)
    assert not (tmp_path / SEGMENT_NAME).exists()

    second.release(clean=True)
    assert (tmp_path / STATE_NAME).read_bytes() == marker_before
    first.release(clean=True)

    third = supervisor(tmp_path, owner_id="third")
    assert third.recover().lock_acquired is True
    third.release(clean=True)


# ------------------------------------------------------- T-965 idempotent
def test_t965_recovery_is_idempotent_and_bounds_reported_ids(tmp_path: Path) -> None:
    write_marker(tmp_path, clean_close=False, owner_id="dead")
    write_segment(
        tmp_path,
        [
            record_line("req_1"),
            record_line("req_2"),
            record_line("req_3"),
            record_line("req_done", status=200),
        ],
    )
    size = _segment_size(tmp_path)
    sup = supervisor(tmp_path, interrupted_ids_max=2)

    first = sup.recover()
    assert first.interrupted_count == 3
    assert first.interrupted_records == ("req_1", "req_2")
    assert sup.recover() == first
    assert _segment_size(tmp_path) == size

    sup.claim()
    assert sup.status().label == "interrupted"
    assert sup.status().interrupted_records == ("req_1", "req_2")
    sup.release(clean=True)
    sup.release(clean=True)
    assert load_marker(tmp_path)["clean_close"] is True


def test_recount_drops_cleared_session_records(tmp_path: Path) -> None:
    write_marker(tmp_path, clean_close=False)
    write_segment(
        tmp_path,
        [
            record_line("req_a", session_id="s_a"),
            record_line("req_b", session_id="s_b"),
        ],
    )
    sup = supervisor(tmp_path)
    report = sup.recover()
    assert report.interrupted_records == ("req_a", "req_b")
    sup.claim()

    recorder = InMemoryNetworkRecorder(
        record_to_disk=True, disk_root=tmp_path, clock=FakeClock(), recording=sup
    )
    assert recorder.clear_disk("s_a").removed == 1
    assert sup.recount("s_a") == 0

    status = sup.status()
    assert status.interrupted_records == ("req_b",)
    assert status.interrupted_count == 1
    assert load_marker(tmp_path)["interrupted_records"] == ["req_b"]
    assert sup.recount("s_b") == 1
    assert segment_lines(tmp_path) == [
        json.dumps(record_line("req_b", session_id="s_b"), sort_keys=True).encode()
    ]

    with pytest.raises(PageHandError) as invalid:
        sup.recount("")
    assert invalid.value.code is ErrorCode.SCHEMA_INVALID


# ------------------------------------------------------- heartbeat / injected OSError
def test_heartbeat_before_recover_and_after_release_writes_nothing(tmp_path: Path) -> None:
    """F-016: liveness only exists while this process holds the lock and is live."""
    sup = supervisor(tmp_path, clock=FakeClock())
    sup.heartbeat()  # no recover: no marker, no lock, no write
    assert not (tmp_path / STATE_NAME).exists()

    sup.recover()
    sup.claim()
    clock = FakeClock()
    sup._clock = clock  # noqa: SLF001 - advance the same injected clock
    clock.advance(250)
    sup.heartbeat()
    first = load_marker(tmp_path)
    assert first["phase"] == "running"
    assert first["heartbeat_ms"] == clock.now_ms()

    sup.release(clean=True)
    before = (tmp_path / STATE_NAME).read_bytes()
    sup.heartbeat()  # released: the marker is terminal, nothing is rewritten
    sup.release(clean=True)
    assert (tmp_path / STATE_NAME).read_bytes() == before


def test_a_heartbeat_never_writes_for_a_degraded_supervisor(tmp_path: Path) -> None:
    live = supervisor(tmp_path, owner_id="live")
    live.recover()
    live.claim()
    degraded = supervisor(tmp_path, owner_id="other")
    assert degraded.recover().label == "degraded"
    before = (tmp_path / STATE_NAME).read_bytes()

    degraded.heartbeat()

    assert (tmp_path / STATE_NAME).read_bytes() == before
    live.release(clean=True)


def test_a_marker_write_failure_is_a_named_artifact_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sup = supervisor(tmp_path)
    path = tmp_path / STATE_NAME
    path.mkdir()  # a directory cannot be replaced atomically by the temp file
    with pytest.raises(PageHandError) as failed:
        sup.recover()
    assert failed.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    assert not path.is_file()


def test_a_tail_repair_fsync_failure_is_a_named_artifact_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_marker(tmp_path, clean_close=False)
    append_raw(tmp_path, b'{"request_id":"req_torn"')
    sup = supervisor(tmp_path)

    def boom(fd: int) -> None:
        raise OSError(5, "Input/output error")

    monkeypatch.setattr("os.fsync", boom)
    with pytest.raises(PageHandError) as failed:
        sup.recover()
    assert failed.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
    assert failed.value.details["reason"] == "Input/output error"


def test_a_lock_release_failure_is_a_named_artifact_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pagehand.adapters.fs import recording_state as module

    sup = supervisor(tmp_path)
    sup.recover()
    sup.claim()

    def boom(fd: int) -> None:
        raise OSError(13, "Permission denied")

    monkeypatch.setattr(module, "_unlock_fd", boom)
    with pytest.raises(PageHandError) as failed:
        sup.release(clean=True)
    assert failed.value.code is ErrorCode.ARTIFACT_WRITE_FAILED
