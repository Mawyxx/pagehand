"""Async job lifecycle — real runner, item-boundary cancel, process-only truth."""

from __future__ import annotations

import asyncio

from pagehand.application.args import (
    optional_int as _int,
)
from pagehand.application.args import (
    optional_str as _opt_str,
)
from pagehand.application.args import (
    required_str as _str,
)
from pagehand.application.collect import CollectService
from pagehand.application.job_store import JobStore
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.task import TaskService
from pagehand.domain.errors import ErrorCode, PageHandError, map_exception
from pagehand.domain.job import Job, JobStatus
from pagehand.ports.clock import Clock

KINDS = ["foreach", "collect", "noop"]
ALLOWED = ["start", "status", "result", "cancel", "list"]


class JobService:
    def __init__(
        self,
        store: JobStore,
        tasks: TaskService,
        collects: CollectService,
        sessions: SessionRegistry,
        clock: Clock,
    ) -> None:
        self._store = store
        self._tasks = tasks
        self._collects = collects
        self._sessions = sessions
        self._clock = clock
        self._running: dict[str, asyncio.Task[None]] = {}
        self._tokens: dict[str, asyncio.Event] = {}

    async def handle(self, action: str, args: dict[str, object]) -> dict[str, object]:
        if action not in ALLOWED:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "unknown job action",
                details={"allowed": ALLOWED},
            )
        if action == "start":
            return await self._start(args)
        session_id = _require_session(args)
        if action == "status":
            return {"job": self._store.get(_str(args, "job_id"), session_id).summary()}
        if action == "result":
            job = self._store.get(_str(args, "job_id"), session_id)
            return {"job": job.summary(), "result": job.result}
        if action == "cancel":
            return {"job": self._cancel(_str(args, "job_id"), session_id).summary()}
        return {"jobs": [job.summary() for job in self._store.list(session_id)]}

    async def purge_session(self, session_id: str) -> int:
        """Session close cancels its jobs and forgets them (no post-close read)."""
        job_ids = {job.job_id for job in self._store.list(session_id)} if session_id else set()
        cancelled: list[asyncio.Task[None]] = []
        for job_id in job_ids:
            token = self._tokens.pop(job_id, None)
            if token is not None:
                token.set()
            running = self._running.pop(job_id, None)
            if running is not None:
                running.cancel()
                cancelled.append(running)
        if cancelled:
            await asyncio.gather(*cancelled, return_exceptions=True)
        return self._store.purge(session_id)

    def is_busy(self, session_id: str) -> bool:
        return self._store.is_busy(session_id)

    async def _start(self, args: dict[str, object]) -> dict[str, object]:
        kind = _str(args, "kind")
        if kind not in KINDS:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "unknown job kind",
                details={"kind": kind, "allowed": KINDS},
            )
        raw_params = args.get("params")
        params: dict[str, object] = raw_params if isinstance(raw_params, dict) else {}
        session_id = _opt_str(args, "session_id") or _opt_str(params, "session_id") or ""
        if kind == "foreach":
            return self._start_foreach(session_id, params)
        if kind == "collect":
            return self._start_collect(session_id, params)
        if not session_id:
            raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "job needs a session_id")
        session = self._session(session_id)
        job = self._store.create("noop", session.session_id, 0)
        self._tokens[job.job_id] = asyncio.Event()
        self._running[job.job_id] = asyncio.create_task(
            self._run_noop(job.job_id, session.session_id)
        )
        return {"job": job.summary()}

    def _start_foreach(
        self,
        session_id: str,
        params: dict[str, object],
    ) -> dict[str, object]:
        task_id = _str(params, "task_id")
        items = params.get("items")
        if not isinstance(items, list):
            raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "foreach job needs items array")
        session = self._session(session_id or _str(params, "session_id"))
        raw_step = params.get("step")
        step = raw_step if isinstance(raw_step, dict) else None
        job = self._store.create("foreach", session.session_id, len(items))
        token = asyncio.Event()
        self._tokens[job.job_id] = token
        self._running[job.job_id] = asyncio.create_task(
            self._run_foreach(
                job.job_id,
                session,
                task_id,
                items,
                step,
                bool(params.get("stop_on_error", False)),
                bool(params.get("retry_failed", False)),
                _opt_str(params, "idempotency_key"),
            )
        )
        return {"job": job.summary(), "scheduled": True}

    def _start_collect(
        self,
        session_id: str,
        params: dict[str, object],
    ) -> dict[str, object]:
        session = self._session(session_id or _str(params, "session_id"))
        raw_schema = params.get("schema")
        schema = raw_schema if isinstance(raw_schema, dict) else None
        schema_name = _opt_str(params, "schema_name")
        if schema is None and schema_name is None:
            raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "collect job needs a schema")
        job = self._store.create("collect", session.session_id, 0)
        token = asyncio.Event()
        self._tokens[job.job_id] = token
        self._running[job.job_id] = asyncio.create_task(
            self._run_collect(job.job_id, session, schema, schema_name, params, token)
        )
        return {"job": job.summary(), "scheduled": True}

    async def _run_foreach(
        self,
        job_id: str,
        session: Session,
        task_id: str,
        items: list[object],
        step: dict[str, object] | None,
        stop_on_error: bool,
        retry_failed: bool,
        template: str | None,
    ) -> None:
        job = self._store.get(job_id, session.session_id).running(self._clock.now_ms())
        self._store.put(job)
        try:
            payload = await self._tasks.foreach(
                session,
                task_id,
                items,
                step,
                stop_on_error=stop_on_error,
                retry_failed=retry_failed,
                template=template,
                cancel_token=self._tokens[job_id],
                progress=lambda delta, total: self._advance(job_id, session.session_id, delta),
            )
            self._finish(job_id, session.session_id, payload)
        except asyncio.CancelledError:
            raise
        except PageHandError as exc:
            self._fail(job_id, session.session_id, exc.code.value)
        except Exception as exc:  # adapter boundary; mapped once, never swallowed
            self._fail(job_id, session.session_id, map_exception(exc).code.value)

    async def _run_collect(
        self,
        job_id: str,
        session: Session,
        schema: dict[str, object] | None,
        schema_name: str | None,
        params: dict[str, object],
        token: asyncio.Event,
    ) -> None:
        job = self._store.get(job_id, session.session_id).running(self._clock.now_ms())
        self._store.put(job)
        try:
            dedupe = params.get("dedupe_by")
            dedupe_by = [str(item) for item in dedupe] if isinstance(dedupe, list) else []
            payload = await self._collects.collect(
                session,
                schema,
                schema_name=schema_name,
                next_spec=params.get("next"),
                max_pages=_int(params, "max_pages"),
                max_items=_int(params, "max_items"),
                dedupe_by=dedupe_by,
                task_id=_opt_str(params, "task_id"),
                cancel_token=token,
            )
            if not self._store.get(job_id, session.session_id).is_terminal():
                self._finish(job_id, session.session_id, payload)
        except asyncio.CancelledError:
            raise
        except PageHandError as exc:
            self._fail(job_id, session.session_id, exc.code.value)
        except Exception as exc:  # adapter boundary; mapped once, never swallowed
            self._fail(job_id, session.session_id, map_exception(exc).code.value)

    async def _run_noop(self, job_id: str, session_id: str) -> None:
        job = self._store.get(job_id, session_id).running(self._clock.now_ms())
        self._store.put(job)
        self._finish(job_id, session_id, {"status": "done", "ok": True})

    def _advance(self, job_id: str, session_id: str, delta: int) -> None:
        job = self._store.get(job_id, session_id)
        if job.is_terminal():
            return
        self._store.put(job.advance(delta, self._clock.now_ms()))

    def _finish(self, job_id: str, session_id: str, payload: dict[str, object]) -> None:
        job = self._store.get(job_id, session_id)
        if job.is_terminal():
            return
        now = self._clock.now_ms()
        status = payload.get("status")
        stop = payload.get("stop_reason")
        if status == "done" or (status is None and stop in {"no_next", "max_pages", "max_items"}):
            self._store.put(job.finish(payload, now))
            return
        if status == "cancelled":
            self._store.put(job.cancel(now))
            return
        reason = payload.get("stop_reason")
        self._store.put(job.fail(str(reason or status or "incomplete"), now))

    def _fail(self, job_id: str, session_id: str, code: str) -> None:
        job = self._store.get(job_id, session_id)
        if not job.is_terminal():
            self._store.put(job.fail(code, self._clock.now_ms()))

    def _cancel(self, job_id: str, session_id: str) -> Job:
        job = self._store.get(job_id, session_id)
        cancelled = job.cancel(self._clock.now_ms())
        token = self._tokens.get(job_id)
        if token is not None:
            token.set()
        return self._store.put(cancelled)

    def _session(self, session_id: str) -> Session:
        if not session_id:
            raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "job needs a session_id")
        return self._sessions.get(session_id)

    async def wait(self, job_id: str) -> None:
        """Await the strong-referenced runner; a public lifecycle handle, not a poll."""
        runner = self._running.get(job_id)
        if runner is not None:
            await runner


def _require_session(args: dict[str, object]) -> str:
    """Job lookups are session-scoped; omission is JOB_NOT_FOUND, never all."""
    session_id = _opt_str(args, "session_id")
    if session_id is None:
        raise PageHandError(
            ErrorCode.JOB_NOT_FOUND,
            "job not found for this session",
            details={"reason": "missing_session"},
        )
    return session_id


__all__ = ["ALLOWED", "KINDS", "JobService", "JobStore", "JobStatus"]
