"""M2 task FSM and ledger — legal edges, illegal jumps, terminal re-entry."""

from __future__ import annotations

import pytest

from pagehand.application.task_item import action_spec, idempotency_key, target
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.task import Task, TaskLedger, TaskStatus


def _task(items: int = 5) -> Task:
    return Task.start(task_id="task_1", session_id="s_1", goal="loop", now_ms=10, items=items)


def _invalid(call: object) -> PageHandError:
    with pytest.raises(PageHandError) as caught:
        if callable(call):
            call()
    return caught.value


def test_ledger_sets_are_disjoint_and_cursor_is_next_index() -> None:
    ledger = TaskLedger(items=3).mark_done(0).mark_failed(1).mark_skipped(2)
    assert ledger.done == (0,)
    assert ledger.failed == (1,)
    assert ledger.skipped == (2,)
    assert ledger.cursor == 3
    replay = ledger.mark_failed(0)
    assert replay.done == ()
    assert replay.failed == (0, 1)
    assert replay.skipped == (2,)
    assert set(replay.done) & set(replay.failed) == set()
    assert replay.cursor == 3


def test_ledger_rejects_overlap_and_out_of_range() -> None:
    with pytest.raises(PageHandError) as caught:
        TaskLedger(items=2, done=(0,), failed=(0,))
    assert caught.value.code is ErrorCode.TASK_INVALID
    with pytest.raises(PageHandError):
        TaskLedger(items=2).mark_done(2)
    with pytest.raises(PageHandError):
        TaskLedger(items=0).mark_done(0)


def test_ledger_rejects_every_invalid_shape() -> None:
    invalid = (
        {"items": -1},
        {"items": 2, "cursor": 3},
        {"items": 3, "done": (1, 0)},
        {"items": 3, "done": (3,)},
        {"items": 3, "done": (0,), "skipped": (0,)},
        {"items": 3, "failed": (1,), "skipped": (1,)},
        {"items": 3, "attempts": -1},
    )
    for kwargs in invalid:
        with pytest.raises(PageHandError) as caught:
            TaskLedger(**kwargs)  # type: ignore[arg-type]
        assert caught.value.code is ErrorCode.TASK_INVALID


def test_cursor_is_monotonic_through_out_of_order_retries() -> None:
    ledger = TaskLedger(items=6)
    for index in range(5):
        ledger = ledger.mark_done(index)
    assert ledger.cursor == 5
    failed = ledger.mark_failed(2)
    assert failed.done == (0, 1, 3, 4)
    assert failed.cursor == 5
    assert failed.retry_failed().cursor == 2


def test_failed_task_requires_retry_failed_to_resume() -> None:
    task = _task(3).with_ledger(
        TaskLedger(items=3).mark_failed(1),
        20,
        status=TaskStatus.FAILED,
    )
    error = _invalid(lambda: task.resume(30))
    assert error.code is ErrorCode.TASK_INVALID
    resumed = task.resume(30, retry_failed=True)
    assert resumed.status is TaskStatus.ACTIVE
    assert resumed.ledger.cursor == 1
    assert resumed.ledger.failed == (1,)


def test_terminal_states_reject_every_transition() -> None:
    done = _task(0).finish(20)
    assert done.status is TaskStatus.DONE
    for call in (
        lambda: done.resume(30),
        lambda: done.cancel(30),
        lambda: done.finish(30),
        lambda: done.pause(30),
    ):
        assert _invalid(call).code is ErrorCode.TASK_INVALID

    cancelled = _task(2).cancel(20)
    assert cancelled.status is TaskStatus.CANCELLED
    for call in (
        lambda: cancelled.resume(30, retry_failed=True),
        lambda: cancelled.cancel(30),
        lambda: cancelled.finish(30),
    ):
        assert _invalid(call).code is ErrorCode.TASK_INVALID


def test_finish_refuses_unfinished_and_failed_items() -> None:
    unfinished = _task(3).with_ledger(TaskLedger(items=3).mark_done(0), 20)
    assert _invalid(lambda: unfinished.finish(30)).code is ErrorCode.TASK_INVALID
    failed = _task(2).with_ledger(TaskLedger(items=2).mark_done(0).mark_failed(1), 20)
    assert failed.finish(30).status is TaskStatus.FAILED


def test_pause_resume_round_trip_and_illegal_pause() -> None:
    task = _task(2)
    paused = task.pause(20)
    assert paused.status is TaskStatus.PAUSED
    assert paused.pause(25).status is TaskStatus.PAUSED
    assert paused.resume(30).status is TaskStatus.ACTIVE
    failed = task.with_ledger(TaskLedger(items=2).mark_failed(0), 20, status=TaskStatus.FAILED)
    assert _invalid(lambda: failed.pause(30)).code is ErrorCode.TASK_INVALID


def test_retry_failed_without_failures_and_pending_projection() -> None:
    ledger = TaskLedger(items=3).mark_done(1)
    assert ledger.pending() == (0, 2)
    assert _invalid(ledger.retry_failed).code is ErrorCode.TASK_INVALID


def test_note_count_limit_is_enforced() -> None:
    task = _task(0).add_note("one", 20, max_chars=10, max_count=1)
    with pytest.raises(PageHandError) as caught:
        task.add_note("two", 30, max_chars=10, max_count=1)
    assert caught.value.code is ErrorCode.TASK_INVALID


def test_task_item_action_merge_and_stable_key() -> None:
    assert action_spec(None, {"element_id": "el_1"}) is None
    assert action_spec({"extract": {"schema_name": "x"}}, {}) is None
    assert action_spec({"action": {"type": "click"}}, {"element_id": "el_1"}) == {
        "type": "click",
        "element_id": "el_1",
    }
    assert action_spec(
        {"invoke": {"type": "click", "element_id_field": "row_id"}},
        {"row_id": "el_9"},
    ) == {"type": "click", "element_id": "el_9"}
    assert action_spec({"type": "press", "key": "Tab"}, {}) == {"type": "press", "key": "Tab"}
    assert target({"ref": 4, "snapshot_id": "snap_1"}) == {"ref": 4, "snapshot_id": "snap_1"}
    assert target("not-an-item") == {}
    assert idempotency_key(None, "task_1", 3, {}) == "task_1:3"
    assert idempotency_key("{task_id}:{row_key}", "task_1", 0, {"row_key": "c1"}) == "task_1:c1"
    with pytest.raises(PageHandError) as caught:
        idempotency_key("{unknown}", "task_1", 0, {})
    assert caught.value.code is ErrorCode.TASK_INVALID


def test_notes_are_bounded_and_never_carry_item_payloads() -> None:
    task = _task(2).add_note("course 5 needs review", 20, max_chars=40, max_count=2)
    summary = task.summary()
    assert summary["notes"] == [{"id": "n1", "text": "course 5 needs review", "at_ms": 20}]
    assert set(summary) == {
        "task_id",
        "session_id",
        "goal",
        "status",
        "cursor",
        "next",
        "done",
        "failed",
        "skipped",
        "items",
        "attempts",
        "ledger",
        "notes",
        "durability",
        "created_ms",
        "updated_ms",
    }
    assert "rows" not in str(summary)
    with pytest.raises(PageHandError):
        task.add_note("", 30, max_chars=40, max_count=2)
    with pytest.raises(PageHandError):
        task.add_note("x" * 41, 30, max_chars=40, max_count=2)
