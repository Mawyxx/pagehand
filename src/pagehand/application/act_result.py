"""Act response projection — one envelope owner for batch action results."""

from __future__ import annotations

from dataclasses import asdict

from pagehand.application.dispatch import DispatchLedger
from pagehand.application.events import EventService
from pagehand.application.observe import ObservationProjector, auto_mode
from pagehand.application.session import Session
from pagehand.domain.actions import ActionSpec
from pagehand.domain.context_budget import measure
from pagehand.domain.diff import diff_models, suggested_actions
from pagehand.domain.errors import ErrorCode, PageHandError, map_exception
from pagehand.domain.model import Navigation, PageModel


def build_payload(
    projector: ObservationProjector,
    *,
    page: PageModel,
    before: PageModel | None,
    results: list[dict[str, object]],
    navigation: Navigation | None,
    partial: bool,
    mode: str,
    elapsed_ms: int,
    dispatch_id: str,
    any_dispatched: bool,
    stop_reason: str,
    network_seq: int | None = None,
) -> dict[str, object]:
    resolved = auto_mode(mode, navigation, partial)
    projected = projector.snapshot_page(page) if resolved == "snapshot" else projector.compact(page)
    diff = diff_models(before, page)
    payload: dict[str, object] = {
        "results": results,
        "partial": partial,
        "stop_reason": stop_reason,
        "navigation": asdict(navigation) if navigation is not None else None,
        "page": None if resolved == "none" else projected["page"],
        "page_revision": page.page_revision,
        "revision": page.revision,
        "cached": page.cached,
        "diff": diff.to_dict(),
        "next_actions": suggested_actions(page),
        "errors": [asdict(error) for error in page.page_errors],
        "timings": {"total_ms": elapsed_ms},
        "dispatched": any_dispatched,
        "safe_to_retry_action": not any_dispatched,
        "dispatch_id": dispatch_id,
        "observe": resolved,
        "network_seq": network_seq,
        "context_budget": projected["context_budget"],
    }
    payload["context_chars"] = measure(payload)
    return payload


def record_action(
    events: EventService | None, session: Session, index: int, kind: str, status: str
) -> None:
    if events is not None:
        events.record_action(session, index=index, action_type=kind, status=status)


def ok_entry(index: int, spec: ActionSpec, nav: Navigation | None) -> dict[str, object]:
    entry: dict[str, object] = {
        "index": index,
        "type": spec.type.value,
        "status": "ok",
        "dispatched": True,
    }
    if nav is not None:
        entry["navigation_observed"] = True
        entry["navigation_id"] = nav.navigation_id
    return entry


def error_entry(
    index: int,
    spec: ActionSpec,
    exc: PageHandError,
    dispatch_id: str,
    *,
    dispatched: bool,
) -> dict[str, object]:
    """One action error; `dispatched` is the explicit tracker value, not a code guess."""
    entry: dict[str, object] = {
        "index": index,
        "type": spec.type.value,
        "status": "error",
        "code": exc.code.value,
        "dispatched": dispatched,
        "outcome_unknown": dispatched,
    }
    if dispatched:
        entry["safe_to_retry_action"] = False
        entry["dispatch_id"] = dispatch_id
    return entry


def unknown_entry(
    index: int,
    spec: ActionSpec,
    cause: PageHandError,
    dispatch_id: str,
    *,
    dispatched: bool,
) -> dict[str, object]:
    """An unexpected failure: keep the cause, report a non-retryable unknown outcome."""
    entry = error_entry(
        index,
        spec,
        PageHandError(ErrorCode.ACTION_OUTCOME_UNKNOWN, "action outcome is unknown"),
        dispatch_id,
        dispatched=dispatched,
    )
    entry["cause"] = cause.code.value
    entry["message"] = cause.message
    return entry


def settle_failed_claim(dispatch: DispatchLedger, dispatch_key: str, any_dispatched: bool) -> None:
    """A failed pre-dispatch path releases; a dispatched path records unknown."""
    if any_dispatched:
        dispatch.commit(dispatch_key, "unknown", dispatched=True)
    else:
        dispatch.release(dispatch_key)


def unknown_after_dispatch(exc: Exception, dispatch_id: str) -> PageHandError:
    """A post-dispatch failure keeps its dispatch id; the caller may reconcile."""
    mapped = map_exception(exc)
    return PageHandError(
        ErrorCode.ACTION_OUTCOME_UNKNOWN,
        "action was dispatched but the outcome is unknown",
        details={
            "code": mapped.code.value,
            "dispatched": True,
            "safe_to_retry_action": False,
            "dispatch_id": dispatch_id,
        },
    )
