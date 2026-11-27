"""Task FSM and ledger — the single owner of task lifecycle truth.

Why: a task outlives one agent context. The ledger must be small, disjoint and
monotonic so `resume` can skip finished work and retry only explicitly failed
work, and so a compaction handoff never carries item payloads (T-367…T-374).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from pagehand.domain.errors import ErrorCode, PageHandError


class TaskStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class TaskNote:
    id: str
    text: str
    at_ms: int


@dataclass(frozen=True, slots=True)
class TaskLedger:
    """Indices only: no values, no payloads, no secrets."""

    items: int = 0
    done: tuple[int, ...] = ()
    failed: tuple[int, ...] = ()
    skipped: tuple[int, ...] = ()
    cursor: int = 0
    attempts: int = 0

    def __post_init__(self) -> None:
        if self.items < 0 or self.cursor < 0 or self.attempts < 0:
            raise _invalid("ledger counters must be non-negative")
        if self.cursor > self.items:
            raise _invalid("cursor cannot exceed item count")
        groups = (self.done, self.failed, self.skipped)
        for group in groups:
            if list(group) != sorted(set(group)):
                raise _invalid("ledger indices must be unique and sorted")
            if any(index < 0 or index >= self.items for index in group):
                raise _invalid("ledger index outside item range")
        if set(self.done) & set(self.failed):
            raise _invalid("done and failed must be disjoint")
        if set(self.done) & set(self.skipped):
            raise _invalid("done and skipped must be disjoint")
        if set(self.failed) & set(self.skipped):
            raise _invalid("failed and skipped must be disjoint")

    def mark_done(self, index: int, *, attempted: bool = True) -> TaskLedger:
        self._check_index(index)
        return replace(
            self,
            done=_plus(self.done, index),
            failed=_minus(self.failed, index),
            skipped=_minus(self.skipped, index),
            cursor=max(self.cursor, index + 1),
            attempts=self.attempts + (1 if attempted else 0),
        )

    def mark_failed(self, index: int, *, attempted: bool = True) -> TaskLedger:
        self._check_index(index)
        return replace(
            self,
            done=_minus(self.done, index),
            failed=_plus(self.failed, index),
            skipped=_minus(self.skipped, index),
            cursor=max(self.cursor, index + 1),
            attempts=self.attempts + (1 if attempted else 0),
        )

    def mark_skipped(self, index: int) -> TaskLedger:
        self._check_index(index)
        return replace(
            self,
            done=_minus(self.done, index),
            failed=_minus(self.failed, index),
            skipped=_plus(self.skipped, index),
            cursor=max(self.cursor, index + 1),
        )

    def retry_failed(self) -> TaskLedger:
        if not self.failed:
            raise _invalid("retry_failed requires at least one failed item")
        return replace(self, cursor=min(self.failed))

    def complete(self) -> bool:
        return len(self.done) + len(self.skipped) == self.items

    def pending(self) -> tuple[int, ...]:
        covered = set(self.done) | set(self.skipped)
        return tuple(index for index in range(self.items) if index not in covered)

    def _check_index(self, index: int) -> None:
        if index < 0 or index >= self.items:
            raise _invalid(f"item index {index} outside 0..{self.items - 1}")


@dataclass(frozen=True, slots=True)
class Task:
    task_id: str
    session_id: str
    goal: str
    status: TaskStatus
    ledger: TaskLedger
    notes: tuple[TaskNote, ...]
    created_ms: int
    updated_ms: int

    @classmethod
    def start(
        cls,
        *,
        task_id: str,
        session_id: str,
        goal: str,
        now_ms: int,
        items: int = 0,
    ) -> Task:
        return cls(
            task_id=task_id,
            session_id=session_id,
            goal=goal,
            status=TaskStatus.ACTIVE,
            ledger=TaskLedger(items=items),
            notes=(),
            created_ms=now_ms,
            updated_ms=now_ms,
        )

    def resume(self, now_ms: int, *, retry_failed: bool = False) -> Task:
        if self.status is TaskStatus.DONE or self.status is TaskStatus.CANCELLED:
            raise _invalid(f"cannot resume a {self.status.value} task")
        if self.status is TaskStatus.FAILED:
            if not retry_failed:
                raise _invalid("failed task requires retry_failed=true")
            ledger = self.ledger.retry_failed()
        else:
            ledger = self.ledger
        return replace(
            self,
            status=TaskStatus.ACTIVE,
            ledger=ledger,
            updated_ms=now_ms,
        )

    def pause(self, now_ms: int) -> Task:
        if self.status is TaskStatus.PAUSED:
            return replace(self, updated_ms=now_ms)
        if self.status is not TaskStatus.ACTIVE:
            raise _invalid(f"cannot pause a {self.status.value} task")
        return replace(self, status=TaskStatus.PAUSED, updated_ms=now_ms)

    def finish(self, now_ms: int) -> Task:
        if self.status not in {TaskStatus.ACTIVE, TaskStatus.PAUSED}:
            raise _invalid(f"cannot finish a {self.status.value} task")
        status = TaskStatus.FAILED if self.ledger.failed else TaskStatus.DONE
        if status is TaskStatus.DONE and not self.ledger.complete():
            raise _invalid("task has unfinished items")
        return replace(self, status=status, updated_ms=now_ms)

    def cancel(self, now_ms: int) -> Task:
        if self.status in {TaskStatus.DONE, TaskStatus.CANCELLED}:
            raise _invalid(f"cannot cancel a {self.status.value} task")
        return replace(self, status=TaskStatus.CANCELLED, updated_ms=now_ms)

    def add_note(self, text: str, now_ms: int, *, max_chars: int, max_count: int) -> Task:
        cleaned = text.strip()
        if not cleaned:
            raise _invalid("note text is empty")
        if len(cleaned) > max_chars:
            raise _invalid(f"note exceeds {max_chars} characters")
        if len(self.notes) >= max_count:
            raise _invalid(f"notes exceed {max_count} entries")
        note = TaskNote(id=f"n{len(self.notes) + 1}", text=cleaned, at_ms=now_ms)
        return replace(self, notes=(*self.notes, note), updated_ms=now_ms)

    def with_ledger(
        self,
        ledger: TaskLedger,
        now_ms: int,
        *,
        status: TaskStatus | None = None,
    ) -> Task:
        return replace(
            self,
            ledger=ledger,
            status=self.status if status is None else status,
            updated_ms=now_ms,
        )

    def summary(self, *, durability: str = "process") -> dict[str, object]:
        return {
            "task_id": self.task_id,
            "session_id": self.session_id,
            "goal": self.goal,
            "status": self.status.value,
            "cursor": self.ledger.cursor,
            "next": self.ledger.cursor,
            "done": len(self.ledger.done),
            "failed": list(self.ledger.failed),
            "skipped": list(self.ledger.skipped),
            "items": self.ledger.items,
            "attempts": self.ledger.attempts,
            "ledger": {
                "items": self.ledger.items,
                "done": len(self.ledger.done),
                "failed": list(self.ledger.failed),
                "skipped": list(self.ledger.skipped),
                "cursor": self.ledger.cursor,
                "attempts": self.ledger.attempts,
            },
            "notes": [
                {"id": note.id, "text": note.text, "at_ms": note.at_ms} for note in self.notes
            ],
            "durability": durability,
            "created_ms": self.created_ms,
            "updated_ms": self.updated_ms,
        }


def _plus(items: tuple[int, ...], index: int) -> tuple[int, ...]:
    return tuple(sorted({*items, index}))


def _minus(items: tuple[int, ...], index: int) -> tuple[int, ...]:
    return tuple(item for item in items if item != index)


def _invalid(message: str) -> PageHandError:
    return PageHandError(ErrorCode.TASK_INVALID, message)
