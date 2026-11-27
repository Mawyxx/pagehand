"""Download reads — list, policy and wait over the session ledger.

Why split from the lifecycle facade: listing pages a read model, policy recounts
the disk and may sweep, and ``wait`` is a future settled by the terminal sinks.
All three are reads with their own bounds and error vocabulary, and keeping them
together keeps the facade thin (A11/K2). The projection itself lives in
``download_views``; this module never formats a record field.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence

from pagehand.application.download_session import DownloadTransitions, SessionDownloads
from pagehand.application.download_views import (
    DownloadCursor,
    list_view,
    policy_short,
    policy_view,
)
from pagehand.application.download_wait import DownloadWaiter
from pagehand.application.session import Session
from pagehand.domain.bounds import Bounds
from pagehand.domain.download import (
    DEFAULT_LIST_LIMIT,
    MAX_LIST_LIMIT,
    DownloadPolicy,
    DownloadRecord,
)
from pagehand.domain.download_state import DownloadEvent, DownloadState
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.clock import Clock
from pagehand.ports.downloads import DownloadStore

WAIT_STATES = frozenset(
    {
        DownloadState.COMPLETED,
        DownloadState.SAVED,
        DownloadState.FAILED,
        DownloadState.BLOCKED,
        DownloadState.CANCELED,
    }
)


class DownloadReadsMixin:
    """List/policy/wait; every result is bounded and value-shaped by the views owner."""

    _store: DownloadStore
    _clock: Clock
    _policy: DownloadPolicy
    _bounds: Bounds
    _states: dict[str, SessionDownloads]
    _transitions: DownloadTransitions
    _state_for: Callable[[Session], SessionDownloads]

    def list(
        self,
        session: Session,
        *,
        state: Sequence[str] | str | None = None,
        since_seq: int | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> dict[str, object]:
        """Newest-first page with exact state/since_seq filters and a seq cursor."""
        ledger_state = self._state_for(session)
        size = self._check_limit(limit)
        states = _states(state)
        floor = _optional_seq(since_seq)
        usage = self._store.usage(ledger_state.profile_key, session.session_id)
        short = policy_short(
            self._policy,
            ledger=ledger_state.ledger,
            usage=usage,
        )
        if not self._policy.enabled:
            return list_view([], next_cursor=None, has_more=False, policy=short)
        rows = ledger_state.ledger.all()
        if states:
            rows = [row for row in rows if row.state in states]
        if floor is not None:
            rows = [row for row in rows if row.seq > floor]
        if cursor:
            after = DownloadCursor.decode(cursor).seq
            rows = [row for row in rows if row.seq < after]
        page = rows[:size]
        has_more = len(rows) > size
        next_cursor = DownloadCursor(page[-1].seq).encode() if has_more else None
        return list_view(page, next_cursor=next_cursor, has_more=has_more, policy=short)

    def policy(self, session: Session) -> dict[str, object]:
        """Read-only effective policy, disk truth and bounded diagnostics."""
        ledger_state = self._state_for(session)
        self._sweep_if_due(session, ledger_state)
        usage = self._store.usage(ledger_state.profile_key, session.session_id)
        return policy_view(
            self._policy,
            ledger=ledger_state.ledger,
            usage=usage,
            diagnostics=ledger_state.diagnostics,
            context_mode=ledger_state.context_mode,
        )

    async def wait(
        self,
        session: Session,
        *,
        download_id: str | None = None,
        download_state: Sequence[str] | str | None = None,
        since_seq: int | None = None,
        timeout_ms: int = 10_000,
    ) -> dict[str, object]:
        """Resolve on a real terminal record; a timeout never fabricates a match."""
        self._bounds.check_timeout(timeout_ms)
        states = _states(download_state) or WAIT_STATES
        floor = _optional_seq(since_seq) or 0
        ledger_state = self._state_for(session)
        started = self._clock.monotonic_ms()
        if download_id is not None:
            known = ledger_state.ledger.get(download_id)
            candidates = [known] if known is not None else []
        else:
            # No id: the first (oldest) terminal record after the floor wins.
            candidates = list(reversed(ledger_state.ledger.all()))
        for record in candidates:
            if record.seq > floor and record.state in states:
                return _match(record, self._clock.monotonic_ms() - started)
        waiter: DownloadWaiter = ledger_state.waiters.add(
            download_id=download_id, states=states, since_seq=floor
        )
        try:
            found = await asyncio.wait_for(waiter.future, timeout_ms / 1000)
        except TimeoutError as exc:
            ledger_state.waiters.drop(waiter)
            raise PageHandError(
                ErrorCode.WAIT_TIMEOUT,
                "download wait timeout",
                details={
                    "condition": "download",
                    "timeout_ms": timeout_ms,
                    "seen": waiter.seen,
                    "download_seq": ledger_state.ledger.seq,
                },
            ) from exc
        elapsed = self._clock.monotonic_ms() - started
        if found is None:
            return {
                "condition": "download",
                "matched": False,
                "reason": "session_close",
                "elapsed_ms": elapsed,
            }
        return _match(found, elapsed)

    def _sweep_if_due(self, session: Session, ledger_state: SessionDownloads) -> None:
        now = self._clock.now_ms()
        last = ledger_state.diagnostics.last_sweep_ms
        if last and now - last <= self._policy.sweep_interval_ms:
            return
        report = self._store.sweep(now)
        ledger_state.diagnostics.sweep_truncated = report.truncated
        ledger_state.diagnostics.last_sweep_ms = now
        transitions = self._transitions
        for record in ledger_state.ledger.all():
            if record.state is not DownloadState.SAVED or not record.path:
                continue
            probe = self._store.probe(record.path)
            if probe.exists and probe.regular and not probe.symlink:
                continue
            transitions.move(
                session, ledger_state, record, DownloadEvent.EXPIRE, reason="retention"
            )
            record.path = None

    def _check_limit(self, limit: int | None) -> int:
        value = DEFAULT_LIST_LIMIT if limit is None else limit
        return self._bounds.check_range("limit", value, low=1, high=MAX_LIST_LIMIT)


def _states(value: Sequence[str] | str | None) -> frozenset[DownloadState] | None:
    if value is None:
        return None
    if isinstance(value, str):
        items: tuple[object, ...] = (value,)
    elif isinstance(value, list | tuple):
        items = tuple(value)
    else:
        raise PageHandError(
            ErrorCode.SCHEMA_INVALID,
            "download state must be a string or a list of strings",
            details={"param": "state", "value": type(value).__name__},
        )
    allowed = {state.value for state in DownloadState}
    found: set[DownloadState] = set()
    for item in items:
        if not isinstance(item, str) or item not in allowed:
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "unknown download state",
                details={"param": "state", "value": str(item)[:120], "allowed": sorted(allowed)},
            )
        found.add(DownloadState(item))
    return frozenset(found)


def _optional_seq(value: int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PageHandError(
            ErrorCode.SCHEMA_INVALID,
            "since_seq must be a non-negative integer",
            details={"param": "since_seq", "value": value},
        )
    return value


def _match(record: DownloadRecord, elapsed_ms: int) -> dict[str, object]:
    return {
        "condition": "download",
        "matched": True,
        "download_id": record.download_id,
        "state": record.state.value,
        "bytes": record.bytes,
        "suggested_filename": record.suggested_filename,
        "reason": record.reason,
        "elapsed_ms": elapsed_ms,
    }


__all__ = ["WAIT_STATES", "DownloadReadsMixin"]
