"""M2-FIX6 — critical act_* branches (A25 100% line+branch).

Why: `act_result.record_action` accepts an optional event sink, because a batch can
run without the events port wired. The `events is None` branch is part of the
critical act_* family and must be executed, not assumed.
"""

from __future__ import annotations

from typing import cast

from pagehand.application.act_result import record_action
from pagehand.application.events import EventService
from pagehand.application.session import Session


class _RecordingSink:
    def __init__(self) -> None:
        self.calls: list[tuple[int, str, str]] = []

    def record_action(self, session: Session, *, index: int, action_type: str, status: str) -> None:
        self.calls.append((index, action_type, status))


def test_record_action_without_event_sink_is_a_silent_noop() -> None:
    session = cast("Session", object())
    assert record_action(None, session, index=0, kind="click", status="ok") is None


def test_record_action_forwards_to_the_configured_sink() -> None:
    sink = _RecordingSink()
    session = cast("Session", object())
    record_action(cast("EventService", sink), session, index=2, kind="fill", status="error")
    assert sink.calls == [(2, "fill", "error")]
