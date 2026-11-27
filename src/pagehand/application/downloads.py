"""Download service — the application owner of the capture download lifecycle.

Why: ``DownloadBridge`` forwards engine facts; this service owns the decision.
Every observed download gets a session-scoped id and a bounded record, completion
applies the byte/quota caps and deletes a blocked copy, save publishes through the
jail under an atomic claim, delete is idempotent, and ``wait`` is settled by the
terminal callbacks instead of polling (ARCH-DOWNLOADS §4–§7, T-1044…T-1049).

Boundaries (K1/K2): the service depends on ports only; the engine handle is never
called under the session lock except for the publish critical section. The sink
callbacks live in ``download_sinks`` and the reads in ``download_reads`` so this
facade only owns construction, the write path and close (A11). All sinks are
audit/event value-free; only the agent-visible record carries the filename.
"""

from __future__ import annotations

from pagehand.application.download_audit import DownloadAudit
from pagehand.application.download_delete import DownloadDeleter
from pagehand.application.download_mime import DownloadMime
from pagehand.application.download_ops import DownloadWriter
from pagehand.application.download_reads import DownloadReadsMixin
from pagehand.application.download_session import (
    DownloadTransitions,
    SessionDownloads,
    finalize_session,
    new_session,
)
from pagehand.application.download_sinks import (
    DownloadSinksMixin,
    SessionLookup,
)
from pagehand.application.download_views import save_view
from pagehand.application.secure_file import SecureFileGuard
from pagehand.application.session import Session
from pagehand.domain.bounds import Bounds
from pagehand.domain.download import DownloadPolicy
from pagehand.domain.download_name import profile_key
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.clock import Clock
from pagehand.ports.downloads import DownloadScope, DownloadSink, DownloadStore
from pagehand.ports.ids import IdGenerator


class DownloadService(DownloadSinksMixin, DownloadReadsMixin, DownloadSink):
    """One service per process; one bounded ledger per session."""

    def __init__(
        self,
        *,
        store: DownloadStore,
        ids: IdGenerator,
        clock: Clock,
        guard: SecureFileGuard,
        sessions: SessionLookup,
        policy: DownloadPolicy | None = None,
        audit: DownloadAudit | None = None,
        mime: DownloadMime | None = None,
        bounds: Bounds | None = None,
    ) -> None:
        self._store = store
        self._ids = ids
        self._clock = clock
        self._sessions = sessions
        self._policy = policy or DownloadPolicy()
        self._audit = audit or DownloadAudit()
        self._bounds = bounds or Bounds()
        self._mime = mime or DownloadMime()
        self._transitions = DownloadTransitions(self._audit)
        self._writer = DownloadWriter(
            store=store,
            guard=guard,
            policy=self._policy,
            transitions=self._transitions,
            audit=self._audit,
        )
        self._deleter = DownloadDeleter(
            store=store,
            transitions=self._transitions,
            audit=self._audit,
        )
        self._states: dict[str, SessionDownloads] = {}

    # -- mutations ---------------------------------------------------------

    async def save(
        self,
        session: Session,
        download_id: str,
        *,
        name: str | None = None,
        overwrite: bool = False,
    ) -> dict[str, object]:
        """Publish a completed record; the typed result is projected once."""
        result = await self._writer.save(
            session,
            self._state_for(session),
            download_id,
            name=name,
            overwrite=overwrite,
        )
        return save_view(result)

    def delete(
        self,
        session: Session,
        download_id: str | None = None,
        *,
        all: bool = False,
    ) -> dict[str, object]:
        """Exactly one of ``download_id`` / ``all=true``; cleanup works when disabled."""
        state = self._state_for(session)
        if all:
            return self._deleter.delete_all(session, state)
        if download_id is None:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "download_delete needs download_id or all=true",
                details={"action": "download_delete"},
            )
        return self._deleter.delete(session, state, download_id)

    async def release(self, session_id: str) -> None:
        """Close: finalize unfinished records, drop staging, settle pending waits.

        ``completed`` → ``discarded``, ``observed``/``in_progress`` → ``canceled``.
        A ``saving`` record is owned by the in-flight save: it either publishes or
        returns to ``completed`` and the startup sweep removes a reserved temp. A
        ``saved`` file survives close and only retention/delete removes it.
        """
        state = self._states.pop(session_id, None)
        if state is None:
            return
        try:
            session = self._live(session_id)
            if session is not None:
                finalize_session(self._transitions, session, state)
                if state.context_mode == "persistent":
                    self._store.release_staging(state.profile_key, session_id)
        finally:
            state.waiters.close()
            state.engine.clear()
            state.ledger.reset()

    async def suspend(self, session_id: str) -> None:
        """Suspend: finalize unfinished records but keep saved ids and their paths.

        Resume must not clear the ledger (a saved record is a durable fact until
        retention/delete), so unlike :meth:`release` this never resets the ledger
        or pops the per-session state. The old staging epoch is removed by the
        session layout owner; the engine handles belong to the closed page and are
        dropped here.
        """
        state = self._states.get(session_id)
        if state is None:
            return
        session = self._live(session_id)
        if session is not None:
            finalize_session(self._transitions, session, state)
        state.waiters.close()
        state.engine.clear()

    @property
    def counters(self) -> dict[str, int]:
        """Bounded labels only (``state:<state>``, ``mime:<source>``); no per-file key."""
        return dict(self._transitions.counters)

    def note_bridge_diagnostics(
        self, session_id: str, *, early_dropped: int = 0, popup_rejected: int = 0
    ) -> None:
        """Intake seam for the bridge counters the tool must surface (D5 binds it)."""
        state = self._states.get(session_id)
        if state is None:
            return
        state.diagnostics.early_dropped = early_dropped
        state.diagnostics.popup_rejected = popup_rejected

    # -- internals ---------------------------------------------------------

    def _state_for(self, session: Session) -> SessionDownloads:
        state = self._states.get(session.session_id)
        if state is None:
            state = new_session(
                session.profile_id,
                profile_key(session.profile_id),
                session.context_mode,
                fileless_max=self._policy.fileless_max,
            )
            self._states[session.session_id] = state
        return state

    def _state_for_scope(self, scope: DownloadScope, session: Session) -> SessionDownloads:
        state = self._states.get(scope.session_id)
        if state is None:
            state = new_session(
                session.profile_id,
                scope.profile_key,
                session.context_mode,
                fileless_max=self._policy.fileless_max,
            )
            self._states[scope.session_id] = state
        return state

    def _live(self, session_id: str) -> Session | None:
        try:
            return self._sessions.peek(session_id)
        except PageHandError:
            return None


__all__ = ["DownloadService", "SessionLookup"]
