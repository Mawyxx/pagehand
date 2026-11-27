"""Task sweep — the only place a task loop dispatches per-item side effects."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from pagehand.application.act_exec import DispatchMark
from pagehand.application.action import ActionService
from pagehand.application.artifacts import ArtifactService
from pagehand.application.auth import AuthGate
from pagehand.application.cancel import CancelToken
from pagehand.application.dispatch import (
    ClaimOutcome,
    DispatchLedger,
    digest_payload,
)
from pagehand.application.extract import ExtractService
from pagehand.application.session import Session
from pagehand.application.task_item import action_spec, idempotency_key, target
from pagehand.domain.actions import parse_action
from pagehand.domain.bounds import Bounds
from pagehand.domain.context_budget import ContextBudget, measure
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.task import Task, TaskLedger, TaskStatus
from pagehand.ports.clock import Clock


class ProgressSink(Protocol):
    def __call__(self, delta: int, total: int) -> None: ...


class Checkpoint(Protocol):
    def __call__(self, task: Task) -> None: ...


@dataclass(frozen=True, slots=True)
class SweepPlan:
    items: tuple[object, ...]
    step: dict[str, object] | None
    template: str | None
    retry_failed: bool = False
    stop_on_error: bool = False
    cancel_token: CancelToken | None = None
    progress: ProgressSink | None = None
    checkpoint: Checkpoint | None = None
    reload: Callable[[], Task] | None = None


class TaskRunner:
    def __init__(
        self,
        *,
        actions: ActionService,
        extracts: ExtractService | None,
        artifacts: ArtifactService | None,
        dispatch: DispatchLedger | None,
        bounds: Bounds,
        clock: Clock,
        auth: AuthGate | None = None,
    ) -> None:
        self._actions = actions
        self._extracts = extracts
        self._artifacts = artifacts
        self._dispatch = dispatch
        self._bounds = bounds
        self._clock = clock
        self._auth = auth

    @property
    def clock(self) -> Clock:
        return self._clock

    @property
    def bounds(self) -> Bounds:
        return self._bounds

    @property
    def dispatch(self) -> DispatchLedger | None:
        return self._dispatch

    @property
    def artifacts(self) -> ArtifactService | None:
        return self._artifacts

    async def run_item(
        self,
        session: Session,
        task: Task,
        index: int,
        item: object,
        plan: SweepPlan,
    ) -> tuple[str, dict[str, object] | None]:
        action = action_spec(plan.step, item)
        if action is None:
            return "skipped", None
        if self._auth is not None:
            # A mid-sweep challenge aborts the remaining items before the next
            # claim exists, so no key is left CLAIMED (A14/A41).
            await self._auth.check(session)
        if self._dispatch is None:
            raise PageHandError(ErrorCode.TASK_INVALID, "task dispatch ledger is not wired")
        key = idempotency_key(plan.template, task.task_id, index, item)
        digest = digest_payload({"action": action, "item": target(item)})
        claim = self._dispatch.claim(
            key,
            digest,
            session_id=session.session_id,
            revision_before=self._actions.revision(session),
        )
        if claim.outcome is ClaimOutcome.EXISTING:
            outcome = "ok" if claim.record.outcome == "ok" else "failed"
            return outcome, None
        if claim.outcome is ClaimOutcome.IN_FLIGHT:
            return "in_flight", None
        mark = DispatchMark()
        try:
            await self._actions.execute(session, parse_action(action, bounds=self._bounds), mark)
            extracted = await self._extract(session, plan.step)
            self._dispatch.commit(
                key,
                "ok",
                revision_after=self._actions.revision(session),
            )
            return "done", extracted
        except PageHandError:
            # Explicit dispatch truth, never error-code membership (ADR 0041).
            if mark.dispatched:
                self._dispatch.commit(key, "unknown")
            else:
                self._dispatch.release(key)
            return "failed", None
        except BaseException:
            # Includes CancelledError: record unknown before re-raising so no
            # item key stays CLAIMED (A14, M2-FIX2).
            self._dispatch.commit(key, "unknown")
            raise

    async def _extract(
        self,
        session: Session,
        step: dict[str, object] | None,
    ) -> dict[str, object] | None:
        spec = step.get("extract") if isinstance(step, dict) else None
        if spec is None or self._extracts is None:
            return None
        if isinstance(spec, str):
            return await self._extracts.extract(session, schema_name=spec)
        if isinstance(spec, dict):
            schema = spec.get("schema") if isinstance(spec.get("schema"), dict) else None
            name = spec.get("schema_name") if isinstance(spec.get("schema_name"), str) else None
            return await self._extracts.extract(session, schema, schema_name=name)
        return None


async def run_sweep(
    runner: TaskRunner,
    session: Session,
    task: Task,
    plan: SweepPlan,
) -> tuple[Task, dict[str, object]]:
    ledger = task.ledger
    order = _order(ledger, len(plan.items), plan.retry_failed)
    rows: list[dict[str, object]] = []
    stop_reason = "complete" if order else "nothing_pending"
    for index in order:
        latest = plan.reload() if plan.reload is not None else task
        reason = _stop_now(plan, latest, ledger)
        if reason is not None:
            stop_reason = reason
            break
        item = plan.items[index] if index < len(plan.items) else None
        outcome, extracted = await runner.run_item(session, task, index, item, plan)
        if outcome == "in_flight":
            stop_reason = "in_flight"
            break
        ledger = _apply(ledger, index, outcome, attempted=outcome in {"done", "failed"})
        task = task.with_ledger(ledger, runner.clock.now_ms())
        if plan.checkpoint is not None:
            plan.checkpoint(task)
        if extracted is not None:
            rows.extend(_rows_from(extracted, index))
        if plan.progress is not None:
            plan.progress(1, ledger.items)
        if outcome == "failed" and plan.stop_on_error:
            stop_reason = "error"
            break
    settled = len(ledger.done) + len(ledger.skipped) + len(ledger.failed) == ledger.items
    task = _finalize(task, ledger, stop_reason, settled, runner.clock.now_ms())
    payload = _payload(task, stop_reason, settled)
    if rows:
        _attach_rows(payload, rows, task, runner)
    payload["context_chars"] = measure(payload)
    return task, payload


def _stop_now(plan: SweepPlan, task: Task, ledger: TaskLedger) -> str | None:
    if plan.cancel_token is not None and plan.cancel_token.is_set():
        return "cancelled"
    status = _status(task, ledger)
    if status is TaskStatus.CANCELLED:
        return "cancelled"
    if status is TaskStatus.PAUSED:
        return "paused"
    return None


def _order(ledger: TaskLedger, total: int, retry_failed: bool) -> list[int]:
    failed = [index for index in ledger.failed if index < total] if retry_failed else []
    covered = set(ledger.done) | set(ledger.skipped) | set(ledger.failed)
    forward = [index for index in range(min(ledger.cursor, total), total) if index not in covered]
    return failed + forward


def _apply(ledger: TaskLedger, index: int, outcome: str, *, attempted: bool) -> TaskLedger:
    if outcome == "done":
        return ledger.mark_done(index, attempted=attempted)
    if outcome == "failed":
        return ledger.mark_failed(index, attempted=attempted)
    return ledger.mark_skipped(index)


def _status(task: Task, ledger: TaskLedger) -> TaskStatus:
    if task.status is TaskStatus.CANCELLED:
        return TaskStatus.CANCELLED
    if task.status is TaskStatus.PAUSED:
        return TaskStatus.PAUSED
    return TaskStatus.ACTIVE


def _finalize(
    task: Task,
    ledger: TaskLedger,
    stop_reason: str,
    settled: bool,
    now_ms: int,
) -> Task:
    if stop_reason == "cancelled":
        paused = TaskStatus.PAUSED if task.status is TaskStatus.ACTIVE else task.status
        return task.with_ledger(ledger, now_ms, status=paused)
    if settled and ledger.failed:
        return task.with_ledger(ledger, now_ms, status=TaskStatus.FAILED)
    if settled:
        return task.with_ledger(ledger, now_ms, status=TaskStatus.DONE)
    return task.with_ledger(ledger, now_ms, status=TaskStatus.ACTIVE)


def _payload(task: Task, stop_reason: str, settled: bool) -> dict[str, object]:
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
        "truncated": not settled,
        "durability": "process",
    }


def _attach_rows(
    payload: dict[str, object],
    rows: list[dict[str, object]],
    task: Task,
    runner: TaskRunner,
) -> None:
    budget = ContextBudget.observe(runner.bounds).chars
    inline_rows = runner.bounds.artifact_inline_rows
    overflow = len(rows) > inline_rows or measure({"rows": rows}) > budget
    if not overflow:
        payload["rows"] = rows[:inline_rows]
        return
    if runner.artifacts is None:
        raise PageHandError(
            ErrorCode.ARTIFACT_TOO_LARGE,
            "rows exceed the inline budget and no artifact store is wired",
            details={"rows": len(rows)},
        )
    manifest = runner.artifacts.manifest(
        f"task-{task.task_id}",
        rows[: runner.bounds.collect_items_max],
    )
    payload["artifact"] = manifest
    payload["summary"] = {"rows": len(rows), "preview": rows[:3]}


def _rows_from(extracted: dict[str, object], index: int) -> list[dict[str, object]]:
    rows = extracted.get("rows")
    if isinstance(rows, list):
        return [{"item_index": index, "row": row} for row in rows if isinstance(row, dict)]
    return [{"item_index": index, "value": extracted}]
