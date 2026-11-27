"""Download engine-callback sink — observe/complete/fail/abort under the caps.

Why a separate mixin: the Playwright bridge calls these four methods from engine
callbacks, and they share one decision path (id → record → cap → transition →
delete a blocked staging copy). Keeping them together keeps ``downloads.py`` (the
lifecycle facade) inside the A11 code-size limit and makes the "never raise into
the engine, never await in observe" rule readable in one place (ARCH §4.5).

The mixin owns no separate state: it uses the service's ledger map, policy,
transitions, MIME resolver and session lookup. A late callback for a closed
session or a terminal record is dropped and counted, never resurrected.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from pagehand.application.download_audit import DownloadAudit
from pagehand.application.download_mime import DownloadMime
from pagehand.application.download_session import DownloadTransitions, SessionDownloads
from pagehand.application.session import Session
from pagehand.domain.download import DownloadPolicy, bounded_reason
from pagehand.domain.download_state import DownloadEvent, DownloadState, advance
from pagehand.domain.errors import PageHandError
from pagehand.ports.clock import Clock
from pagehand.ports.downloads import (
    DownloadFacts,
    DownloadScope,
    DownloadStore,
    DownloadTransfer,
    ObservedDecision,
)
from pagehand.ports.ids import IdGenerator

OBSERVED = DownloadState.OBSERVED
IN_PROGRESS = DownloadState.IN_PROGRESS


class SessionLookup(Protocol):
    """The one fact the async sinks need: a live session, without touching it."""

    def peek(self, session_id: str) -> Session: ...


class DownloadSinksMixin:
    """One async/sync decision path for every engine callback."""

    _store: DownloadStore
    _ids: IdGenerator
    _clock: Clock
    _policy: DownloadPolicy
    _mime: DownloadMime
    _audit: DownloadAudit
    _transitions: DownloadTransitions
    _states: dict[str, SessionDownloads]
    _sessions: SessionLookup
    _state_for_scope: Callable[[DownloadScope, Session], SessionDownloads]
    _live: Callable[[str], Session | None]

    # -- engine callbacks --------------------------------------------------

    def on_observed(
        self,
        scope: DownloadScope,
        facts: DownloadFacts,
        transfer: DownloadTransfer,
    ) -> ObservedDecision:
        """Allocation-only; never awaits and never raises into the engine."""
        try:
            return self._observe(scope, transfer)
        except PageHandError:
            self._fail_observe()
            return ObservedDecision(download_id="", monitor=False)
        except Exception:  # engine boundary: the download is canceled, never retried
            self._fail_observe()
            return ObservedDecision(download_id="", monitor=False)

    async def on_completed(
        self,
        scope: DownloadScope,
        download_id: str,
        facts: DownloadFacts,
        transfer: DownloadTransfer,
    ) -> None:
        session = self._live(scope.session_id)
        state = self._states.get(scope.session_id)
        if session is None or state is None:
            self._late(state)
            return
        record = state.ledger.get(download_id)
        if record is None or record.state is not IN_PROGRESS:
            self._late(state)
            return
        record.bytes = facts.bytes
        record.staging_path = facts.staging_path
        if facts.bytes > self._policy.max_bytes:
            self._transitions.move(session, state, record, DownloadEvent.BLOCK, reason="size_limit")
            await self._discard(state, download_id, transfer)
            return
        if self._over_quota(session, state, facts):
            self._transitions.move(
                session, state, record, DownloadEvent.BLOCK, reason="quota_limit"
            )
            await self._discard(state, download_id, transfer)
            return
        record.completed_ms = self._clock.now_ms()
        record.mime, record.mime_source = self._mime.mime_for(session, record.url)
        self._transitions.count(f"mime:{record.mime_source}")
        self._transitions.move(session, state, record, DownloadEvent.COMPLETE)

    async def on_failed(
        self,
        scope: DownloadScope,
        download_id: str,
        reason: str,
        transfer: DownloadTransfer,
    ) -> None:
        session = self._live(scope.session_id)
        state = self._states.get(scope.session_id)
        record = state.ledger.get(download_id) if state is not None else None
        if session is None or state is None or record is None:
            self._late(state)
            return
        if record.state is not IN_PROGRESS:
            self._late(state)
            return
        self._transitions.move(
            session, state, record, DownloadEvent.FAIL, reason=bounded_reason(reason)
        )
        state.engine.pop(download_id, None)

    async def on_aborted(
        self,
        scope: DownloadScope,
        download_id: str,
        transfer: DownloadTransfer,
    ) -> None:
        session = self._live(scope.session_id)
        state = self._states.get(scope.session_id)
        record = state.ledger.get(download_id) if state is not None else None
        if session is None or state is None or record is None:
            self._late(state)
            return
        if record.state not in {OBSERVED, IN_PROGRESS}:
            self._late(state)
            return
        self._transitions.move(session, state, record, DownloadEvent.ABORT, reason="session_close")
        state.engine.pop(download_id, None)

    # -- internals ---------------------------------------------------------

    def _observe(self, scope: DownloadScope, transfer: DownloadTransfer) -> ObservedDecision:
        if not self._policy.enabled:
            # Fail closed: a disabled policy never creates a row or a staging copy.
            self._transitions.count("disabled_dropped")
            return ObservedDecision(download_id="", monitor=False)
        session = self._sessions.peek(scope.session_id)
        state = self._state_for_scope(scope, session)
        download_id = self._ids.download()
        record = state.ledger.create(
            download_id,
            suggested_filename=str(getattr(transfer, "suggested_filename", "") or ""),
            url=str(getattr(transfer, "url", "") or ""),
            page_url=str(getattr(transfer, "page_url", "") or ""),
            at_ms=self._clock.now_ms(),
        )
        state.engine[download_id] = transfer
        self._audit.note(scope.session_id, download_id=download_id, state=record.state)
        if state.ledger.byte_owning() >= self._policy.max_files:
            self._transitions.move(session, state, record, DownloadEvent.BLOCK, reason="file_limit")
            state.engine.pop(download_id, None)
            return ObservedDecision(download_id=download_id, monitor=False)
        record.state = advance(record.state, DownloadEvent.START)
        return ObservedDecision(download_id=download_id, monitor=True)

    def _over_quota(self, session: Session, state: SessionDownloads, facts: DownloadFacts) -> bool:
        usage = self._store.usage(state.profile_key, session.session_id)
        if state.context_mode == "persistent":
            staging_prev = max(0, usage.staging_bytes - facts.bytes)
        else:
            staging_prev = state.ledger.unsaved_bytes()
        return usage.published_bytes + staging_prev + facts.bytes > self._policy.quota_bytes

    async def _discard(
        self, state: SessionDownloads, download_id: str, transfer: DownloadTransfer
    ) -> None:
        state.engine.pop(download_id, None)
        try:
            await transfer.delete()
        except Exception:  # cleanup failure is counted; the blocked state stands
            self._fail_cleanup()

    def _late(self, state: SessionDownloads | None) -> None:
        self._transitions.count("late_callback")
        if state is not None:
            state.diagnostics.late_callbacks += 1

    def _fail_observe(self) -> None:
        self._transitions.count("observe_error")

    def _fail_cleanup(self) -> None:
        self._transitions.count("cleanup_error")


__all__ = ["DownloadSinksMixin"]
