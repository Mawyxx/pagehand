"""Batch state machine — one owner for per-action dispatch outcomes (ADR 0041).

Why: the aggregate (`any_dispatched`, `post_dispatch_error`, `stop_reason`) and the
per-action envelope must be produced from the explicit `DispatchMark`, never from an
error-code class. Keeping these transitions here makes `ActionService` a thin
orchestrator (A11/K2).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pagehand.application.act_exec import DispatchMark
from pagehand.application.act_result import (
    error_entry,
    ok_entry,
    record_action,
    unknown_entry,
)
from pagehand.application.events import EventService
from pagehand.application.session import Session
from pagehand.domain.actions import ActionSpec
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Navigation


@dataclass(slots=True)
class BatchState:
    """Per-call batch truth: results, partial/navigation state, dispatch aggregate."""

    results: list[dict[str, object]] = field(default_factory=list)
    partial: bool = False
    navigation: Navigation | None = None
    any_dispatched: bool = False
    post_dispatch_error: bool = False
    stop_reason: str = "complete"


def handle_error(
    events: EventService | None,
    session: Session,
    index: int,
    spec: ActionSpec,
    exc: PageHandError,
    dispatch_id: str,
    batch: BatchState,
    mark: DispatchMark,
    *,
    continue_on_error: bool,
) -> bool:
    """Record a named failure; return True to continue the batch."""
    batch.any_dispatched = batch.any_dispatched or mark.dispatched
    batch.post_dispatch_error = batch.post_dispatch_error or mark.dispatched
    batch.results.append(error_entry(index, spec, exc, dispatch_id, dispatched=mark.dispatched))
    record_action(events, session, index, spec.type.value, "error")
    batch.partial = True
    if exc.code is ErrorCode.AUTH_REQUIRED:
        batch.stop_reason = "auth_required"
        return False
    if not continue_on_error:
        batch.stop_reason = "error"
        return False
    return True


def handle_crash(
    events: EventService | None,
    session: Session,
    index: int,
    spec: ActionSpec,
    mapped: PageHandError,
    dispatch_id: str,
    batch: BatchState,
    mark: DispatchMark,
) -> bool:
    """An unexpected failure: bare error if provably pre-dispatch, else unknown."""
    if not mark.dispatched and not batch.any_dispatched:
        raise mapped
    batch.any_dispatched = batch.any_dispatched or mark.dispatched
    batch.post_dispatch_error = True
    batch.results.append(
        unknown_entry(index, spec, mapped, dispatch_id, dispatched=mark.dispatched)
    )
    record_action(events, session, index, spec.type.value, "error")
    batch.partial = True
    batch.stop_reason = "error"
    return False


def handle_ok(
    events: EventService | None,
    session: Session,
    index: int,
    spec: ActionSpec,
    nav: Navigation | None,
    batch: BatchState,
    mark: DispatchMark,
    *,
    stop_on_navigation: bool,
) -> bool:
    batch.any_dispatched = batch.any_dispatched or mark.dispatched
    if batch.navigation is None:
        batch.navigation = nav
    batch.results.append(ok_entry(index, spec, nav))
    record_action(events, session, index, spec.type.value, "ok")
    if nav is not None and stop_on_navigation:
        batch.partial = True
        batch.stop_reason = "navigation"
        return False
    return True
