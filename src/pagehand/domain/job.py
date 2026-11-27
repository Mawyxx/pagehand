"""Job FSM — the single owner of async job lifecycle truth.

Why: a job is a long-running side-effect owner. Terminal states must never
regress, and progress must never move backwards, or a client cannot tell a real
completion from a late duplicate (T-372/T-507).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from pagehand.domain.errors import ErrorCode, PageHandError


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL = frozenset({JobStatus.DONE, JobStatus.FAILED, JobStatus.CANCELLED})


@dataclass(frozen=True, slots=True)
class Job:
    job_id: str
    kind: str
    session_id: str
    status: JobStatus
    done: int
    total: int
    result: dict[str, object] | None
    error: str | None
    created_ms: int
    updated_ms: int

    @classmethod
    def queued(
        cls,
        *,
        job_id: str,
        kind: str,
        session_id: str,
        total: int,
        now_ms: int,
    ) -> Job:
        if total < 0:
            raise _invalid("job total must be non-negative")
        return cls(
            job_id=job_id,
            kind=kind,
            session_id=session_id,
            status=JobStatus.QUEUED,
            done=0,
            total=total,
            result=None,
            error=None,
            created_ms=now_ms,
            updated_ms=now_ms,
        )

    def running(self, now_ms: int) -> Job:
        if self.status is JobStatus.RUNNING:
            return replace(self, updated_ms=now_ms)
        if self.status not in {JobStatus.QUEUED, JobStatus.PAUSED}:
            raise _invalid(f"cannot run a {self.status.value} job")
        return replace(self, status=JobStatus.RUNNING, updated_ms=now_ms)

    def pause(self, now_ms: int) -> Job:
        if self.status is JobStatus.PAUSED:
            return replace(self, updated_ms=now_ms)
        if self.status not in {JobStatus.QUEUED, JobStatus.RUNNING}:
            raise _invalid(f"cannot pause a {self.status.value} job")
        return replace(self, status=JobStatus.PAUSED, updated_ms=now_ms)

    def advance(self, count: int, now_ms: int) -> Job:
        self._check_active()
        if count < 0:
            raise _invalid("progress step must be non-negative")
        if self.done + count > self.total:
            raise _invalid("progress cannot exceed total")
        return replace(self, done=self.done + count, updated_ms=now_ms)

    def finish(self, result: dict[str, object], now_ms: int) -> Job:
        if self.status not in {JobStatus.RUNNING, JobStatus.PAUSED}:
            raise _invalid(f"cannot finish a {self.status.value} job")
        return replace(
            self,
            status=JobStatus.DONE,
            done=self.total,
            result=dict(result),
            updated_ms=now_ms,
        )

    def fail(self, error: str, now_ms: int) -> Job:
        if self.status in TERMINAL:
            raise _invalid(f"cannot fail a {self.status.value} job")
        return replace(self, status=JobStatus.FAILED, error=error, updated_ms=now_ms)

    def cancel(self, now_ms: int) -> Job:
        if self.status in {JobStatus.DONE, JobStatus.FAILED, JobStatus.CANCELLED}:
            raise _invalid(f"cannot cancel a {self.status.value} job")
        return replace(self, status=JobStatus.CANCELLED, updated_ms=now_ms)

    def is_terminal(self) -> bool:
        return self.status in TERMINAL

    def summary(self, *, include_result: bool = True) -> dict[str, object]:
        payload: dict[str, object] = {
            "job_id": self.job_id,
            "kind": self.kind,
            "session_id": self.session_id,
            "status": self.status.value,
            "done": self.done,
            "total": self.total,
            "progress": 0 if self.total == 0 else round(self.done / self.total, 4),
            "error": self.error,
            "durability": "process",
            "created_ms": self.created_ms,
            "updated_ms": self.updated_ms,
        }
        if include_result:
            payload["result"] = self.result
        return payload

    def _check_active(self) -> None:
        if self.status in TERMINAL:
            raise _invalid(f"job is already {self.status.value}")
        if self.status is JobStatus.QUEUED:
            raise _invalid("queued job has no progress")


def _invalid(message: str) -> PageHandError:
    return PageHandError(ErrorCode.JOB_INVALID, message)
