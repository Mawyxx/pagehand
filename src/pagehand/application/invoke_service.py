"""Semantic invoke execution: plan, dry-run, idempotency, one-call result."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, cast

from pagehand.application.auth import AuthGate
from pagehand.application.dispatch import (
    PRE_DISPATCH,
    ClaimOutcome,
    DispatchLedger,
    digest_payload,
)
from pagehand.application.idempotency import IdempotencyStore
from pagehand.application.observe import ObservationProjector, resolve_observe
from pagehand.application.plan_exec import InvokePlanExecutor
from pagehand.application.resolve import ElementResolver
from pagehand.application.session import Session
from pagehand.application.snapshot import SnapshotService
from pagehand.domain.context_budget import measure
from pagehand.domain.diff import PageDiff, diff_models, suggested_actions
from pagehand.domain.errors import ErrorCode, PageHandError, map_exception
from pagehand.domain.invoke import InvokePlan
from pagehand.domain.invoke import plan as plan_invoke
from pagehand.domain.model import Element, Form, PageError, PageModel


class InvokeService:
    def __init__(
        self,
        snapshots: SnapshotService,
        resolver: ElementResolver,
        executor: InvokePlanExecutor,
        idempotency: IdempotencyStore,
        projector: ObservationProjector | None = None,
        dispatch: DispatchLedger | None = None,
        auth: AuthGate | None = None,
    ) -> None:
        self._snapshots = snapshots
        self._resolver = resolver
        self._executor = executor
        self._idempotency = idempotency
        self._projector = projector or ObservationProjector()
        self._auth = auth
        if dispatch is None:
            raise ValueError("InvokeService requires a DispatchLedger")
        self._dispatch = dispatch

    async def invoke(self, session: Session, args: dict[str, object]) -> dict[str, object]:
        mode = resolve_observe(str(args.get("observe", "auto")))
        element = await self._resolver.resolve_dict(session, args)
        model = self._snapshots.last_model_for(session)
        if model is None:
            model = await self._snapshots.observe(session)
        normalized, form = _binding(model, element, args)
        plan = plan_invoke(
            element,
            form,
            normalized,
            allow_extra=bool(args.get("allow_extra", False)),
            allow_hidden=bool(args.get("allow_hidden", False)),
        )
        if bool(args.get("dry_run", False)):
            return {
                "plan": asdict(plan),
                "executable": plan.executable,
                "errors": [],
                "network_seq": session.network_seq,
            }
        key = args.get("idempotency_key")
        payload: dict[str, object] = {
            "element_id": element.id,
            "values": cast(dict[str, object], normalized),
        }
        if isinstance(key, str) and key:
            cached = self._idempotency.get(key, payload)
            if cached is not None:
                return _with_network_seq(cached, session)
        dispatch_key = key if isinstance(key, str) and key else self._new_key(session)
        claim = self._dispatch.claim(
            dispatch_key,
            digest_payload(payload),
            session_id=session.session_id,
            revision_before=model.page_revision,
        )
        if claim.outcome is ClaimOutcome.EXISTING:
            return _existing(claim.record.dispatch_id, claim.record.outcome, session)
        if claim.outcome is ClaimOutcome.IN_FLIGHT:
            raise PageHandError(
                ErrorCode.ACTION_OUTCOME_UNKNOWN,
                "an identical action is already in flight",
                details={
                    "dispatched": True,
                    "safe_to_retry_action": False,
                    "dispatch_id": claim.record.dispatch_id,
                    "reason": "in_flight",
                },
            )
        return await self._execute(
            session,
            element,
            plan,
            model,
            key,
            payload,
            mode,
            dispatch_key,
            claim.record.dispatch_id,
        )

    def _new_key(self, session: Session) -> str:
        return self._dispatch.next_key(f"invoke:{session.session_id}")

    async def _execute(
        self,
        session: Session,
        element: Element,
        plan: InvokePlan,
        before: PageModel,
        key: object,
        payload: dict[str, object],
        mode: str,
        dispatch_key: str,
        dispatch_id: str,
    ) -> dict[str, object]:
        try:
            navigation = await self._executor.execute(
                session, element, plan, recheck=self._recheck(session)
            )
            page = await self._snapshots.observe(session, refresh=True)
            resolved = "snapshot" if mode == "auto" else mode
            projected = (
                self._projector.snapshot_page(page)
                if resolved == "snapshot"
                else self._projector.compact(page)
            )
            diff = diff_models(before, page)
            result: dict[str, object] = {
                "status": "ok",
                "operation": plan.operation,
                "form_id": plan.form_id,
                "navigation": asdict(navigation) if navigation is not None else None,
                "page": None if resolved == "none" else projected["page"],
                "page_revision": page.page_revision,
                "revision": page.revision,
                "cached": page.cached,
                "diff": diff.to_dict(),
                "next_actions": suggested_actions(page),
                "errors": [_error_payload(error) for error in page.page_errors],
                "observe": resolved,
                "context_budget": projected["context_budget"],
                "dispatched": True,
                "safe_to_retry_action": False,
                "dispatch_id": dispatch_id,
                "network_seq": session.network_seq,
            }
            result["context_chars"] = measure(result)
            self._dispatch.commit(
                dispatch_key,
                "ok",
                revision_after=page.page_revision,
                diff=_diff_counts(diff),
            )
            if isinstance(key, str) and key:
                self._idempotency.put(
                    key, payload, {"status": "ok", "snapshot_id": page.snapshot_id}
                )
            return result
        except PageHandError as exc:
            if exc.code in PRE_DISPATCH:
                self._dispatch.release(dispatch_key)
                raise
            self._dispatch.commit(
                dispatch_key,
                "unknown",
                revision_after=self._current_revision(session),
                diff={},
            )
            raise PageHandError(
                ErrorCode.ACTION_OUTCOME_UNKNOWN,
                "action was dispatched but the outcome is unknown",
                details={
                    "code": exc.code.value,
                    "dispatched": True,
                    "safe_to_retry_action": False,
                    "dispatch_id": dispatch_id,
                },
            ) from exc
        except Exception as exc:  # unexpected post-dispatch failure → unknown, never retryable
            self._dispatch.commit(
                dispatch_key,
                "unknown",
                revision_after=self._current_revision(session),
                diff={},
            )
            raise PageHandError(
                ErrorCode.ACTION_OUTCOME_UNKNOWN,
                "action was dispatched but the outcome is unknown",
                details={
                    "code": map_exception(exc).code.value,
                    "dispatched": True,
                    "safe_to_retry_action": False,
                    "dispatch_id": dispatch_id,
                },
            ) from exc
        except BaseException:
            # Cancellation/abort after the claim: record an unknown outcome and
            # re-raise. A caller must never find a forever-CLAIMED key.
            self._dispatch.commit(
                dispatch_key,
                "unknown",
                revision_after=self._current_revision(session),
                diff={},
            )
            raise

    def _recheck(self, session: Session) -> Any:
        auth = self._auth
        if auth is None:
            return None

        async def check() -> None:
            await auth.check(session)

        return check

    def _current_revision(self, session: Session) -> str | None:
        model = self._snapshots.last_model_for(session)
        return None if model is None else model.page_revision


def _binding(
    model: PageModel,
    element: Element,
    args: dict[str, object],
) -> tuple[dict[str, str], Form | None]:
    form = next(
        (item for item in model.forms if item.id == element.bindings.form_id),
        None,
    )
    values = args.get("values")
    normalized = (
        {str(key): str(value) for key, value in values.items()} if isinstance(values, dict) else {}
    )
    if normalized and form is None:
        raise PageHandError(
            ErrorCode.FORM_NOT_BOUND,
            "values require a bound form",
            details={"element_id": element.id},
        )
    return normalized, form


def _existing(dispatch_id: str, outcome: str | None, session: Session) -> dict[str, object]:
    return {
        "status": outcome or "unknown",
        "replayed": True,
        "dispatched": False,
        "safe_to_retry_action": False,
        "dispatch_id": dispatch_id,
        "network_seq": session.network_seq,
    }


def _with_network_seq(result: dict[str, object], session: Session) -> dict[str, object]:
    """Add only the cursor to a cached/replayed invoke result; never a dump."""
    return {**result, "network_seq": session.network_seq}


def _diff_counts(diff: PageDiff) -> dict[str, int]:
    return {
        "added": len(diff.added),
        "removed": len(diff.removed),
        "changed": len(diff.changed),
    }


def _error_payload(error: PageError) -> dict[str, object]:
    return {"message": error.message, "url": error.url, "line": error.line, "column": error.column}
