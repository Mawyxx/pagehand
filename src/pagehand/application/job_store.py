"""Job store — process-only registry with one stable job id per start.

Lookups are session-scoped and strict: an omitted or mismatched session is the
same JOB_NOT_FOUND, never a fail-open full registry read (M2-FIX2, A41).
"""

from __future__ import annotations

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.job import Job
from pagehand.ports.clock import Clock
from pagehand.ports.ids import IdGenerator


class JobStore:
    def __init__(self, ids: IdGenerator, clock: Clock) -> None:
        self._ids = ids
        self._clock = clock
        self._jobs: dict[str, Job] = {}

    def create(self, kind: str, session_id: str, total: int) -> Job:
        job = Job.queued(
            job_id=self._ids.job(),
            kind=kind,
            session_id=session_id,
            total=max(0, total),
            now_ms=self._clock.now_ms(),
        )
        self._jobs[job.job_id] = job
        return job

    def get(self, job_id: str, session_id: str) -> Job:
        job = self._jobs.get(job_id) if session_id else None
        if job is None or job.session_id != session_id:
            raise PageHandError(
                ErrorCode.JOB_NOT_FOUND,
                "job not found",
                details={
                    "job_id": job_id,
                    "reason": "missing_session" if not session_id else "session_mismatch",
                },
            )
        return job

    def put(self, job: Job) -> Job:
        self._jobs[job.job_id] = job
        return job

    def list(self, session_id: str) -> list[Job]:
        if not session_id:
            raise PageHandError(
                ErrorCode.JOB_NOT_FOUND,
                "job not found for this session",
                details={"reason": "missing_session"},
            )
        return [job for job in self._jobs.values() if job.session_id == session_id]

    def purge(self, session_id: str) -> int:
        job_ids = [job_id for job_id, job in self._jobs.items() if job.session_id == session_id]
        for job_id in job_ids:
            self._jobs.pop(job_id, None)
        return len(job_ids)

    def is_busy(self, session_id: str) -> bool:
        """Any non-terminal job owns the page until it settles."""
        return any(
            job.session_id == session_id and not job.is_terminal() for job in self._jobs.values()
        )
