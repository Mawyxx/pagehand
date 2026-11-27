"""Act/invoke execution and server-side waits — no page logic in tools."""

from __future__ import annotations

from pathlib import Path

from pagehand.application.act_batch import BatchState, handle_crash, handle_error, handle_ok
from pagehand.application.act_dispatch import claim_batch
from pagehand.application.act_exec import ActionExecutor, DispatchMark
from pagehand.application.act_result import (
    build_payload,
    record_action,
    settle_failed_claim,
    unknown_after_dispatch,
)
from pagehand.application.auth import AuthGate
from pagehand.application.dispatch import DispatchLedger
from pagehand.application.events import EventService
from pagehand.application.idempotency import IdempotencyStore
from pagehand.application.invoke_service import InvokeService
from pagehand.application.navigation import NavigationSupervisor
from pagehand.application.observe import ObservationProjector, resolve_observe
from pagehand.application.plan_exec import InvokePlanExecutor
from pagehand.application.resolve import ElementResolver
from pagehand.application.session import Session
from pagehand.application.snapshot import SnapshotService
from pagehand.application.transport_guard import TransportGuard
from pagehand.application.wait import WaitService
from pagehand.domain.actions import ActionSpec, parse_batch
from pagehand.domain.bounds import Bounds
from pagehand.domain.errors import PageHandError, map_exception
from pagehand.domain.model import Element, Navigation
from pagehand.domain.safety import upload_extensions


class ActionService:
    def __init__(
        self,
        snapshots: SnapshotService,
        waits: WaitService,
        navigation: NavigationSupervisor,
        idempotency: IdempotencyStore,
        projector: ObservationProjector | None = None,
        events: EventService | None = None,
        dispatch: DispatchLedger | None = None,
        bounds: Bounds | None = None,
        upload_root: Path | None = None,
        upload_max_bytes: int = 25_000_000,
        upload_allowed: frozenset[str] | None = None,
        auth: AuthGate | None = None,
        guard: TransportGuard | None = None,
    ) -> None:
        self._snapshots = snapshots
        self._navigation = navigation
        self._idempotency = idempotency
        self._projector = projector or ObservationProjector()
        self._events = events
        self._bounds = bounds or Bounds()
        self._auth = auth
        self._guard = guard
        if dispatch is None:
            raise ValueError("ActionService requires a DispatchLedger")
        self._dispatch = dispatch
        self._resolver = ElementResolver(snapshots)
        self._executor = ActionExecutor(
            self._resolver,
            navigation,
            waits,
            upload_root=upload_root,
            upload_max_bytes=upload_max_bytes,
            upload_allowed=upload_allowed or upload_extensions(),
        )
        self._invokes = InvokeService(
            snapshots,
            self._resolver,
            InvokePlanExecutor(self._resolver, navigation),
            idempotency,
            projector=self._projector,
            dispatch=dispatch,
            auth=auth,
        )

    async def act(
        self,
        session: Session,
        actions: list[dict[str, object]],
        *,
        continue_on_error: bool = False,
        stop_on_navigation: bool = True,
        observe: str = "auto",
        secret_handle: str | None = None,
    ) -> dict[str, object]:
        mode = resolve_observe(observe)
        specs = parse_batch(actions, max_actions=self._bounds.max_actions, bounds=self._bounds)
        before = self._snapshots.last_model_for(session)
        started = self._navigation.clock_millis()
        dispatch_key, dispatch_id = claim_batch(
            self._dispatch,
            session.session_id,
            specs,
            before,
            opaque=secret_handle,
        )
        batch = BatchState()
        try:
            await self._navigation.ensure_ready(session)
            await self._run_batch(
                session,
                specs,
                dispatch_id,
                batch,
                continue_on_error=continue_on_error,
                stop_on_navigation=stop_on_navigation,
            )
            await self._navigation.ensure_ready(session)
            page = await self._snapshots.observe(session, refresh=True)
        except BaseException as exc:
            settle_failed_claim(self._dispatch, dispatch_key, batch.any_dispatched)
            if batch.any_dispatched and isinstance(exc, Exception):
                raise unknown_after_dispatch(exc, dispatch_id) from exc
            raise
        if batch.any_dispatched:
            self._dispatch.commit(
                dispatch_key,
                "unknown" if batch.post_dispatch_error else "ok",
                dispatched=True,
                revision_after=page.page_revision,
                diff={},
            )
        else:
            # Nothing was dispatched: release before any commit so the ledger is
            # never "committed/dispatched=false" (reconcile says not_applied).
            self._dispatch.release(dispatch_key)
        return build_payload(
            self._projector,
            page=page,
            before=before,
            results=batch.results,
            navigation=batch.navigation,
            partial=batch.partial,
            mode=mode,
            elapsed_ms=self._navigation.clock_millis() - started,
            dispatch_id=dispatch_id,
            any_dispatched=batch.any_dispatched,
            stop_reason=batch.stop_reason,
            network_seq=session.network_seq,
        )

    async def _run_batch(
        self,
        session: Session,
        specs: tuple[ActionSpec, ...],
        dispatch_id: str,
        batch: BatchState,
        *,
        continue_on_error: bool,
        stop_on_navigation: bool,
    ) -> None:
        for index, spec in enumerate(specs):
            running = await self._step(
                session,
                index,
                spec,
                dispatch_id,
                batch,
                continue_on_error=continue_on_error,
                stop_on_navigation=stop_on_navigation,
            )
            if not running:
                break

    async def _step(
        self,
        session: Session,
        index: int,
        spec: ActionSpec,
        dispatch_id: str,
        batch: BatchState,
        *,
        continue_on_error: bool,
        stop_on_navigation: bool,
    ) -> bool:
        mark = DispatchMark()
        try:
            if self._auth is not None:
                # A challenge that appears after action N aborts N+1.. with
                # AUTH_REQUIRED; no remaining side effect is dispatched (A41).
                await self._auth.check(session)
            nav = await self.execute(session, spec, mark)
            if nav is not None and self._guard is not None:
                # A write that observed 429/503 is reported, never re-sent (T-877).
                self._guard.check_act_result(session, nav, action=spec.type.value)
        except PageHandError as exc:
            return handle_error(
                self._events,
                session,
                index,
                spec,
                exc,
                dispatch_id,
                batch,
                mark,
                continue_on_error=continue_on_error,
            )
        except Exception as exc:
            guarded = None if self._guard is None else self._guard.proxy_error(session, exc)
            if guarded is not None:
                return handle_error(
                    self._events,
                    session,
                    index,
                    spec,
                    guarded,
                    dispatch_id,
                    batch,
                    mark,
                    continue_on_error=continue_on_error,
                )
            mapped = map_exception(exc)
            return handle_crash(
                self._events, session, index, spec, mapped, dispatch_id, batch, mark
            )
        except BaseException:
            batch.any_dispatched = batch.any_dispatched or mark.dispatched
            raise
        return handle_ok(
            self._events,
            session,
            index,
            spec,
            nav,
            batch,
            mark,
            stop_on_navigation=stop_on_navigation,
        )

    async def execute(
        self,
        session: Session,
        spec: ActionSpec,
        mark: DispatchMark | None = None,
    ) -> Navigation | None:
        return await self._executor.execute(session, spec, mark)

    async def resolve_element(self, session: Session, element_id: str) -> Element:
        """Resolve the element whose identity a secret's field binding must match."""
        return await self._resolver.resolve_id(session, element_id)

    async def invoke(self, session: Session, args: dict[str, object]) -> dict[str, object]:
        return await self._invokes.invoke(session, args)

    def revision(self, session: Session) -> str:
        return self._snapshots.current_revision(session)

    async def click_selector(
        self,
        session: Session,
        selector: str,
        *,
        wait_for: str = "navigation",
    ) -> Navigation | None:
        """Own selector-driven clicks (collect next-page) without a second engine."""
        navigation = await session.page.click(
            selector,
            wait_for_navigation=wait_for == "navigation",
        )
        await self._navigation.ensure_ready(session)
        if navigation is not None:
            self._navigation.note(session, navigation)
        record_action(self._events, session, index=0, kind="click", status="ok")
        return navigation
