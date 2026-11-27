"""Runtime aspect — one place that leases, counts and checkpoints mutating calls.

Why: an action without the write lease can interleave with another owner, and an
autosave that runs outside the action lifecycle either misses the action or
records a consistent snapshot mid-flight. The transport calls this aspect; every
page-mutating tool passes through the same order:
lease -> begin_action (in_flight) -> tool -> end_action -> note_action -> tick.

A post-effect checkpoint failure is reported as a warning, never as the action
result: the browser already changed state, so replacing a committed action with
a plain storage error would invite a duplicate retry (M3-FIX2, ADR 0053).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping

from pagehand.application.checkpoint import CheckpointService
from pagehand.application.leases import LeaseRegistry
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.checkpoint import Checkpoint, SessionPhase
from pagehand.domain.errors import PageHandError, map_exception
from pagehand.ports.clock import Clock

_READ_ACTIONS: dict[str, frozenset[str]] = {
    "page_extract": frozenset({"get", "list"}),
    "page_task": frozenset({"status", "list", "get"}),
    "page_job": frozenset({"status", "result", "list"}),
    "page_tabs": frozenset({"list"}),
    "page_handoff": frozenset({"status", "events"}),
    "page_storage": frozenset(
        {
            "cookie_list",
            "cookie_export",
            "storage_list",
            "storage_get",
            "idb_list",
            "idb_store_list",
            "idb_keys",
            "idb_get",
            "cache_list",
            "cache_keys",
            "state_export",
        }
    ),
    "page_secret": frozenset({"add", "status", "revoke"}),
}
_MUTATING_TOOLS = frozenset(
    {
        "page_nav",
        "page_act",
        "page_invoke",
        "page_extract",
        "page_task",
        "page_foreach",
        "page_collect",
        "page_job",
        "page_tabs",
        "page_handoff",
        "page_storage",
        "page_secret",
    }
)


def mutating(name: str, args: Mapping[str, object]) -> bool:
    if name not in _MUTATING_TOOLS:
        return False
    allowed = _READ_ACTIONS.get(name)
    if allowed is None:
        return True
    action = args.get("action") or args.get("mode")
    return not (isinstance(action, str) and action in allowed)


class RuntimeAspect:
    def __init__(
        self,
        sessions: SessionRegistry,
        leases: LeaseRegistry,
        checkpoints: CheckpointService,
        clock: Clock,
    ) -> None:
        self._sessions = sessions
        self._leases = leases
        self._checkpoints = checkpoints
        self._clock = clock

    async def around(
        self,
        name: str,
        args: Mapping[str, object],
        call: Callable[[], Awaitable[dict[str, object]]],
    ) -> dict[str, object]:
        session = self._session(args)
        if session is None or not mutating(name, args):
            return await call()
        owner = session.owner_id
        self._leases.acquire(session_id=session.session_id, owner_id=owner, mode="write")
        self._leases.begin_action(session.session_id, owner)
        session.in_flight += 1
        try:
            result = await call()
        except BaseException as exc:
            failures = self._settle(session)
            checkpoint_failure = await self._tick_safely(session)
            self._annotate_error(exc, failures, checkpoint_failure)
            raise
        failures = self._settle(session)
        checkpoint_failure = await self._tick_safely(session)
        self._annotate_result(result, failures, checkpoint_failure)
        return result

    def _settle(self, session: Session) -> list[PageHandError]:
        """End the action; cleanup failures are warnings, never a result rewrite."""
        session.in_flight = max(0, session.in_flight - 1)
        failures: list[PageHandError] = []
        try:
            self._leases.end_action(session.session_id)
        except PageHandError as exc:
            failures.append(exc)
        session.note_action(self._clock.now_ms())
        return failures

    async def _tick_safely(self, session: Session) -> PageHandError | None:
        try:
            await self.checkpoint_now(session, forced=self._checkpoints.should_checkpoint(session))
        except PageHandError as exc:
            return exc
        except Exception as exc:  # adapter failure at the autosave boundary
            return map_exception(exc)
        return None

    async def checkpoint_now(self, session: Session, *, forced: bool = False) -> Checkpoint | None:
        """Production autosave: a mid-action tick is explicitly inconsistent."""
        return await self._checkpoints.tick(
            session, forced=forced, consistent=session.in_flight == 0
        )

    @staticmethod
    def _warnings(result: dict[str, object]) -> list[object]:
        raw = result.get("warnings")
        if isinstance(raw, list):
            return raw
        created: list[object] = []
        result["warnings"] = created
        return created

    def _annotate_result(
        self,
        result: dict[str, object],
        failures: list[PageHandError],
        checkpoint_failure: PageHandError | None,
    ) -> None:
        if checkpoint_failure is not None:
            self._warnings(result).append(
                {
                    "code": checkpoint_failure.code.value,
                    "message": "state_write_failed",
                }
            )
            result["state_write_failed"] = True
            result["state_error"] = checkpoint_failure.code.value
            result["safe_to_retry_action"] = False
        if failures:
            for failure in failures:
                self._warnings(result).append(
                    {"code": failure.code.value, "message": "lease_release_failed"}
                )
            result["safe_to_retry_action"] = False

    @staticmethod
    def _annotate_error(
        exc: BaseException,
        failures: list[PageHandError],
        checkpoint_failure: PageHandError | None,
    ) -> None:
        """Keep the original failure; attach the checkpoint truth to it."""
        if not isinstance(exc, PageHandError):
            return
        details = exc.details
        if checkpoint_failure is not None:
            details["state_write_failed"] = True
            details["state_error"] = checkpoint_failure.code.value
        if failures:
            details["lease_release_failed"] = [failure.code.value for failure in failures]

    def _session(self, args: Mapping[str, object]) -> Session | None:
        raw = args.get("session_id")
        if not isinstance(raw, str) or not raw:
            return None
        try:
            session = self._sessions.peek(raw)
        except PageHandError:
            return None
        if session.phase() not in {SessionPhase.ACTIVE, SessionPhase.IDLE}:
            return None
        return session


__all__ = ["RuntimeAspect", "mutating"]
