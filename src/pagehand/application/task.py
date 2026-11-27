"""Task service — start/status/note/resume/finish/cancel and a resumable sweep."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import cast

from pagehand.application.action import ActionService
from pagehand.application.args import (
    optional_str as _opt_str,
)
from pagehand.application.args import (
    required_str as _str,
)
from pagehand.application.artifacts import ArtifactService
from pagehand.application.auth import AuthGate
from pagehand.application.cancel import CancelToken
from pagehand.application.dispatch import DispatchLedger
from pagehand.application.extract import ExtractService
from pagehand.application.session import Session
from pagehand.application.task_store import TaskPlan, TaskStore
from pagehand.application.task_sweep import (
    ProgressSink,
    SweepPlan,
    TaskRunner,
    run_sweep,
)
from pagehand.domain.bounds import Bounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.task import Task, TaskStatus
from pagehand.ports.clock import Clock

ALLOWED = ["start", "status", "note", "resume", "finish", "cancel", "list"]
_SECRET_NOTE = re.compile(r"(sk_live_|sk_test_|Bearer\s|password\s*=)", re.IGNORECASE)


class TaskService:
    def __init__(
        self,
        store: TaskStore,
        actions: ActionService,
        *,
        clock: Clock,
        bounds: Bounds | None = None,
        extracts: ExtractService | None = None,
        artifacts: ArtifactService | None = None,
        dispatch: DispatchLedger | None = None,
        auth: AuthGate | None = None,
    ) -> None:
        self._store = store
        self._clock = clock
        self._bounds = bounds or Bounds()
        self._extracts = extracts
        self._artifacts = artifacts
        self._dispatch = dispatch
        self._runner = TaskRunner(
            actions=actions,
            extracts=extracts,
            artifacts=artifacts,
            dispatch=dispatch,
            bounds=self._bounds,
            clock=clock,
            auth=auth,
        )

    async def handle(self, action: str, args: dict[str, object]) -> dict[str, object]:
        if action not in ALLOWED:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "unknown task action",
                details={"allowed": ALLOWED},
            )
        session_id = _require_session(args)
        if action == "start":
            task = self._store.start(
                _str(args, "goal"),
                session_id,
                items=len(_items(args)),
            )
            return {"task": task.summary()}
        if action == "status":
            return {"task": self._store.get(_str(args, "task_id"), session_id).summary()}
        if action == "note":
            return {"task": self._note(args, session_id).summary()}
        if action == "resume":
            return await self._resume(args, session_id)
        if action == "finish":
            task = self._store.get(_str(args, "task_id"), session_id).finish(self._clock.now_ms())
            return {"task": self._store.put(task).summary()}
        if action == "cancel":
            task = self._store.get(_str(args, "task_id"), session_id).cancel(self._clock.now_ms())
            return {"task": self._store.put(task).summary()}
        return {"tasks": [task.summary() for task in self._store.list(session_id)]}

    async def foreach(
        self,
        session: Session,
        task_id: str,
        items: list[object],
        step: dict[str, object] | None,
        *,
        stop_on_error: bool = False,
        retry_failed: bool = False,
        template: str | None = None,
        cancel_token: CancelToken | None = None,
        progress: ProgressSink | None = None,
    ) -> dict[str, object]:
        task = self._store.get(task_id, session.session_id)
        self._bounds.check_foreach(len(items))
        self._store.claim(session.session_id, task_id)
        try:
            plan = self._plan(task, items, step, template)
            task = self._store.put(self._with_items(task, len(items)))
            if not items:
                finished = task.finish(self._clock.now_ms())
                self._store.put(finished)
                return _sweep_payload(finished, stop_reason="empty", truncated=False)
            task = task.resume(self._clock.now_ms(), retry_failed=retry_failed)
            self._store.put(task)
            return await self._run(
                session, task, plan, stop_on_error, retry_failed, cancel_token, progress
            )
        finally:
            self._store.release(session.session_id)

    async def _resume(self, args: dict[str, object], session_id: str) -> dict[str, object]:
        task_id = _str(args, "task_id")
        task = self._store.get(task_id, session_id)
        retry_failed = bool(args.get("retry_failed", False))
        items = _items(args)
        if items:
            self._bounds.check_range("items", len(items), low=0, high=self._bounds.max_actions)
        step = args.get("step") if isinstance(args.get("step"), dict) else None
        if items or step is not None:
            plan = self._plan(task, items, cast("dict[str, object] | None", step), None)
            self._store.set_plan(task_id, plan)
        stored = self._store.get_plan(task_id)
        if stored is not None:
            task = self._store.put(self._with_items(task, len(stored.items)))
        self._store.claim(session_id, task_id)
        try:
            from_cursor = task.ledger.cursor
            task = self._store.put(task.resume(self._clock.now_ms(), retry_failed=retry_failed))
            if stored is None or not _has_work(task, stored):
                return {
                    "task": task.summary(),
                    "resumed_from": from_cursor,
                    "stop_reason": "nothing_pending",
                }
            session = _session(args, session_id)
            result = await self._run(session, task, stored, False, retry_failed, None, None)
            result["resumed_from"] = from_cursor
            return result
        finally:
            self._store.release(session_id)

    async def _run(
        self,
        session: Session,
        task: Task,
        plan: TaskPlan,
        stop_on_error: bool,
        retry_failed: bool,
        cancel_token: CancelToken | None,
        progress: ProgressSink | None,
    ) -> dict[str, object]:
        sweep = SweepPlan(
            items=plan.items,
            step=plan.step,
            template=plan.template,
            retry_failed=retry_failed,
            stop_on_error=stop_on_error,
            cancel_token=cancel_token,
            progress=progress,
            checkpoint=self._checkpoint,
            reload=lambda: self._store.get(task.task_id, task.session_id),
        )
        final, payload = await run_sweep(self._runner, session, task, sweep)
        final = self._merge(final)
        self._store.put(final)
        payload["status"] = final.status.value
        payload["task"] = final.summary()
        return payload

    def _checkpoint(self, task: Task) -> None:
        self._store.put(self._merge(task))

    def _merge(self, task: Task) -> Task:
        current = self._store.get(task.task_id, task.session_id)
        status = TaskStatus.CANCELLED if current.status is TaskStatus.CANCELLED else task.status
        return replace(task, status=status, notes=current.notes)

    def purge_session(self, session_id: str) -> int:
        return self._store.purge(session_id)

    def is_busy(self, session_id: str) -> bool:
        return self._store.is_busy(session_id)

    def _note(self, args: dict[str, object], session_id: str) -> Task:
        text = _str(args, "text")
        if _SECRET_NOTE.search(text):
            raise PageHandError(
                ErrorCode.POLICY_BLOCKED,
                "note looks like a secret and was refused",
            )
        task = self._store.get(_str(args, "task_id"), session_id)
        updated = task.add_note(
            text,
            self._clock.now_ms(),
            max_chars=self._bounds.note_max_chars,
            max_count=self._bounds.note_max_count,
        )
        return self._store.put(updated)

    def _plan(
        self,
        task: Task,
        items: list[object],
        step: dict[str, object] | None,
        template: str | None,
    ) -> TaskPlan:
        existing = self._store.get_plan(task.task_id)
        if not items and existing is not None:
            return existing
        return TaskPlan(items=tuple(items), step=step, template=template)

    def _with_items(self, task: Task, count: int) -> Task:
        if task.ledger.items == count:
            return task
        ledger = task.ledger
        for index in (*ledger.done, *ledger.failed, *ledger.skipped):
            if index >= count:
                raise PageHandError(
                    ErrorCode.TASK_INVALID,
                    "item set shrank below recorded indices",
                    details={"items": count, "index": index},
                )
        return task.with_ledger(replace(ledger, items=count), self._clock.now_ms())


def _has_work(task: Task, plan: TaskPlan) -> bool:
    if task.status is TaskStatus.DONE or task.status is TaskStatus.CANCELLED:
        return False
    if task.ledger.failed:
        return True
    return bool(task.ledger.pending()) and task.ledger.cursor < min(
        task.ledger.items, len(plan.items)
    )


def _sweep_payload(task: Task, *, stop_reason: str, truncated: bool) -> dict[str, object]:
    summary = task.summary()
    return {
        "task_id": task.task_id,
        "status": task.status.value,
        "done": summary["done"],
        "failed": summary["failed"],
        "skipped": summary["skipped"],
        "cursor": summary["cursor"],
        "items": summary["items"],
        "attempts": summary["attempts"],
        "ledger": summary["ledger"],
        "stop_reason": stop_reason,
        "truncated": truncated,
        "task": summary,
    }


def _items(args: dict[str, object]) -> list[object]:
    value = args.get("items")
    if value is None:
        return []
    if not isinstance(value, list):
        raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "items must be an array")
    return list(value)


def _session(args: dict[str, object], session_id: str) -> Session:
    value = args.get("session")
    if isinstance(value, Session):
        return value
    raise PageHandError(
        ErrorCode.TASK_INVALID,
        "resume with a plan requires a live session",
        details={"session_id": session_id},
    )


def _require_session(args: dict[str, object]) -> str:
    """Every task action is session-scoped; omission is NOT_FOUND, never all."""
    session_id = _opt_str(args, "session_id")
    if session_id is None:
        raise PageHandError(
            ErrorCode.TASK_NOT_FOUND,
            "task not found for this session",
            details={"reason": "missing_session"},
        )
    return session_id
