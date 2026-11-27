"""M2 job FSM — progress monotonic and terminal states immutable."""

from __future__ import annotations

import pytest

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.job import Job, JobStatus


def _job(total: int = 4) -> Job:
    return Job.queued(job_id="job_1", kind="foreach", session_id="s_1", total=total, now_ms=10)


def _invalid(call: object) -> PageHandError:
    with pytest.raises(PageHandError) as caught:
        if callable(call):
            call()
    return caught.value


def test_queued_running_done_progress_is_monotonic() -> None:
    job = _job(4).running(20)
    assert job.status is JobStatus.RUNNING
    job = job.advance(2, 30).advance(2, 40)
    assert (job.done, job.total) == (4, 4)
    assert job.summary()["progress"] == 1.0
    done = job.finish({"ok": True}, 50)
    assert done.status is JobStatus.DONE
    assert done.result == {"ok": True}
    assert done.summary()["done"] == 4


def test_advance_cannot_regress_or_exceed_total() -> None:
    job = _job(4).running(20).advance(3, 30)
    assert _invalid(lambda: job.advance(-1, 40)).code is ErrorCode.JOB_INVALID
    assert _invalid(lambda: job.advance(2, 40)).code is ErrorCode.JOB_INVALID
    assert job.advance(1, 40).done == 4


def test_terminal_job_rejects_cancel_and_every_other_transition() -> None:
    done = _job(0).running(20).finish({"ok": True}, 30)
    for call in (
        lambda: done.cancel(40),
        lambda: done.fail("late", 40),
        lambda: done.advance(0, 40),
        lambda: done.running(40),
        lambda: done.pause(40),
        lambda: done.finish({"ok": False}, 40),
    ):
        assert _invalid(call).code is ErrorCode.JOB_INVALID

    cancelled = _job(2).cancel(20)
    assert cancelled.status is JobStatus.CANCELLED
    assert _invalid(lambda: cancelled.cancel(30)).code is ErrorCode.JOB_INVALID
    assert _invalid(lambda: cancelled.running(30)).code is ErrorCode.JOB_INVALID


def test_queued_and_running_jobs_can_be_cancelled() -> None:
    queued = _job(2).cancel(20)
    assert queued.status is JobStatus.CANCELLED
    running = _job(2).running(20).advance(1, 30).cancel(40)
    assert running.status is JobStatus.CANCELLED
    assert running.done == 1


def test_failure_is_terminal_and_pause_round_trip() -> None:
    paused = _job(3).running(20).pause(30)
    assert paused.status is JobStatus.PAUSED
    assert paused.pause(35).status is JobStatus.PAUSED
    assert paused.running(40).status is JobStatus.RUNNING
    assert paused.running(40).running(45).status is JobStatus.RUNNING
    failed = paused.fail("TASK_FAILED", 50)
    assert failed.status is JobStatus.FAILED
    assert failed.error == "TASK_FAILED"
    assert _invalid(lambda: failed.running(60)).code is ErrorCode.JOB_INVALID


def test_invalid_construction_and_queued_progress() -> None:
    with pytest.raises(PageHandError) as caught:
        Job.queued(job_id="job_x", kind="noop", session_id="s", total=-1, now_ms=10)
    assert caught.value.code is ErrorCode.JOB_INVALID
    queued = _job(2)
    assert _invalid(lambda: queued.advance(1, 20)).code is ErrorCode.JOB_INVALID
