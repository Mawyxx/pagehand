"""Network waits — read the one recorder, never a second buffer or heuristic.

``page_wait_for(condition=network_idle|response)`` must be a network-fact claim
(T-889). Idle comes from the recorder's own in-flight/quiet data
(``NetworkActivity``) rather than Playwright's load-state heuristic; a response
wait polls the same journal with the one filter owner. A timeout names the last
``network_seq`` so the caller can read exactly what was (not) observed.
"""

from __future__ import annotations

from collections.abc import Mapping

from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.bounds import Bounds, NetworkBounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.network_filter import compile_filter
from pagehand.ports.clock import Clock, Sleeper
from pagehand.ports.network import NetworkRecorder

_POLL_MS = 50


class NetworkWait:
    def __init__(
        self,
        recorder: NetworkRecorder,
        sessions: SessionRegistry,
        clock: Clock,
        sleeper: Sleeper,
        *,
        bounds: Bounds | None = None,
        network_bounds: NetworkBounds | None = None,
    ) -> None:
        self._recorder = recorder
        self._sessions = sessions
        self._clock = clock
        self._sleeper = sleeper
        self._bounds = bounds or Bounds()
        self._network_bounds = network_bounds or NetworkBounds()

    async def wait_idle(
        self, session: Session, *, quiet_ms: int, timeout_ms: int
    ) -> dict[str, object]:
        """Return once nothing is in flight and the journal has been quiet."""
        live = self._sessions.get(session.session_id)
        quiet = self._quiet(quiet_ms)
        deadline = self._clock.monotonic_ms() + timeout_ms
        while True:
            activity = self._recorder.activity(live.session_id)
            elapsed_quiet = (
                None
                if activity.last_change_ms is None
                else self._clock.now_ms() - activity.last_change_ms
            )
            if activity.in_flight == 0 and (elapsed_quiet is None or elapsed_quiet >= quiet):
                return {
                    "in_flight": 0,
                    "quiet_ms": quiet,
                    "network_seq": live.network_seq,
                }
            self._check_deadline(
                "network_idle",
                deadline,
                {"network_seq": live.network_seq, "in_flight": activity.in_flight},
            )
            await self._sleeper.sleep_ms(_POLL_MS)

    async def wait_response(
        self,
        session: Session,
        *,
        filters: Mapping[str, object] | None,
        timeout_ms: int,
    ) -> dict[str, object]:
        """Return the first matching response after the caller's cursor.

        The default cursor is the session epoch at wait entry, so a second wait
        never returns an old response; ``since_seq`` is the explicit opt-out for
        "explain what already happened". The cursor is exclusive (T-889).
        """
        live = self._sessions.get(session.session_id)
        compiled = compile_filter(filters, bounds=self._network_bounds)
        cursor = live.network_seq if compiled.since_seq is None else compiled.since_seq
        deadline = self._clock.monotonic_ms() + timeout_ms
        while True:
            page = self._recorder.query(
                live.session_id,
                compiled,
                limit=self._network_bounds.page_max,
                after_seq=cursor,
                network_seq=live.network_seq,
            )
            answered = next(
                (record for record in page.records if record.status is not None),
                None,
            )
            if answered is not None:
                return {
                    "request_id": answered.request_id,
                    "status": answered.status,
                    "seq": answered.seq,
                    "method": answered.method,
                    "url": answered.url,
                    "network_seq": live.network_seq,
                }
            self._check_deadline(
                "response",
                deadline,
                {"network_seq": live.network_seq},
            )
            await self._sleeper.sleep_ms(_POLL_MS)

    # -- internals ---------------------------------------------------------

    def _quiet(self, quiet_ms: int) -> int:
        if isinstance(quiet_ms, bool) or not isinstance(quiet_ms, int) or quiet_ms < 0:
            raise PageHandError(
                ErrorCode.SCHEMA_INVALID,
                "quiet_ms must be a non-negative integer",
                details={"param": "quiet_ms"},
            )
        return min(quiet_ms, self._bounds.max_timeout_ms)

    def _check_deadline(self, condition: str, deadline: int, extra: dict[str, object]) -> None:
        if self._clock.monotonic_ms() < deadline:
            return
        details: dict[str, object] = {"condition": condition}
        details.update(extra)
        raise PageHandError(ErrorCode.WAIT_TIMEOUT, "wait timeout", details=details)


__all__ = ["NetworkWait"]
