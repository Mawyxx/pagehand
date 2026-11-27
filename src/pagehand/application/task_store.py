"""Task store — process-only task registry, writer claim and continuation plan.

Every lookup is session-scoped: a caller that omits its session gets the same
answer as a caller asking for a stranger's task — TASK_NOT_FOUND. There is no
fail-open "session_id is None => return the record" path (M2-FIX2, A41).
"""

from __future__ import annotations

from dataclasses import dataclass

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.task import Task, TaskStatus
from pagehand.ports.clock import Clock
from pagehand.ports.ids import IdGenerator

_TERMINAL_STATUSES = frozenset({TaskStatus.DONE, TaskStatus.FAILED, TaskStatus.CANCELLED})


@dataclass(frozen=True, slots=True)
class TaskPlan:
    items: tuple[object, ...]
    step: dict[str, object] | None
    template: str | None


class TaskStore:
    def __init__(self, ids: IdGenerator, clock: Clock) -> None:
        self._ids = ids
        self._clock = clock
        self._tasks: dict[str, Task] = {}
        self._plans: dict[str, TaskPlan] = {}
        self._writers: dict[str, str] = {}

    def start(self, goal: str, session_id: str, *, items: int = 0) -> Task:
        if not session_id:
            raise PageHandError(
                ErrorCode.TASK_NOT_FOUND,
                "task not found for this session",
                details={"reason": "missing_session"},
            )
        task = Task.start(
            task_id=self._ids.task(),
            session_id=session_id,
            goal=goal,
            now_ms=self._clock.now_ms(),
            items=items,
        )
        self._tasks[task.task_id] = task
        return task

    def get(self, task_id: str, session_id: str) -> Task:
        task = self._tasks.get(task_id) if session_id else None
        if task is None or task.session_id != session_id:
            raise PageHandError(
                ErrorCode.TASK_NOT_FOUND,
                "task not found",
                details={
                    "task_id": task_id,
                    "reason": "missing_session" if not session_id else "session_mismatch",
                },
            )
        return task

    def put(self, task: Task) -> Task:
        self._tasks[task.task_id] = task
        return task

    def list(self, session_id: str) -> list[Task]:
        if not session_id:
            raise PageHandError(
                ErrorCode.TASK_NOT_FOUND,
                "task not found for this session",
                details={"reason": "missing_session"},
            )
        return [task for task in self._tasks.values() if task.session_id == session_id]

    def set_plan(self, task_id: str, plan: TaskPlan) -> None:
        self._plans[task_id] = plan

    def get_plan(self, task_id: str) -> TaskPlan | None:
        return self._plans.get(task_id)

    def claim(self, session_id: str, task_id: str) -> None:
        if not session_id:
            raise PageHandError(
                ErrorCode.TASK_BUSY,
                "a writer needs a session",
                details={"reason": "missing_session"},
            )
        if session_id in self._writers:
            raise PageHandError(
                ErrorCode.TASK_BUSY,
                "another writer owns this session",
                details={"session_id": session_id, "writer": self._writers[session_id]},
            )
        self._writers[session_id] = task_id

    def release(self, session_id: str) -> None:
        self._writers.pop(session_id, None)

    def is_busy(self, session_id: str) -> bool:
        """A writer claim or any live task keeps an idle sweep away from the page."""
        if session_id in self._writers:
            return True
        return any(
            task.session_id == session_id and task.status not in _TERMINAL_STATUSES
            for task in self._tasks.values()
        )

    def purge(self, session_id: str) -> int:
        """Session close removes its tasks/plans; a later read is NOT_FOUND."""
        task_ids = [
            task_id for task_id, task in self._tasks.items() if task.session_id == session_id
        ]
        for task_id in task_ids:
            self._tasks.pop(task_id, None)
            self._plans.pop(task_id, None)
        self._writers.pop(session_id, None)
        return len(task_ids)
