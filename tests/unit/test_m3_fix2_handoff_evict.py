"""M3-FIX2 — terminal handoffs expire with their result TTL and stay bounded."""

from __future__ import annotations

from tests.unit.test_m3_handoff import RESULT_TTL_MS, make_harness


async def test_terminal_handoff_is_evicted_after_result_ttl() -> None:
    harness = await make_harness()
    try:
        request = await harness.coordinator.request(
            session_id=harness.session.session_id, reason="auth", wait=False
        )
        handoff_id = str(request["handoff_id"])
        cancelled = await harness.coordinator.cancel(handoff_id=handoff_id)
        assert cancelled["cancelled"] is True
        assert handoff_id in harness.coordinator._handoffs  # noqa: SLF001 - registry under test

        harness.clock.advance(RESULT_TTL_MS + 1)
        await harness.coordinator.expire()

        assert handoff_id not in harness.coordinator._handoffs  # noqa: SLF001
        assert harness.session.session_id not in harness.coordinator._last_by_session  # noqa: SLF001
        status = harness.coordinator.status(handoff_id=handoff_id)
        assert status["state"] == "idle"
        events = harness.coordinator.events(handoff_id=handoff_id)
        assert events["events"]
    finally:
        harness.coordinator.close()
        await harness.sessions.close_all()


async def test_terminal_handoff_registry_is_bounded() -> None:
    harness = await make_harness()
    try:
        for _ in range(132):
            request = await harness.coordinator.request(
                session_id=harness.session.session_id, reason="auth", wait=False
            )
            await harness.coordinator.cancel(handoff_id=str(request["handoff_id"]))
        await harness.coordinator.expire()
        assert len(harness.coordinator._handoffs) <= 128  # noqa: SLF001
    finally:
        harness.coordinator.close()
        await harness.sessions.close_all()


async def test_close_clears_a_terminal_handoff_timer() -> None:
    harness = await make_harness()
    try:
        request = await harness.coordinator.request(
            session_id=harness.session.session_id, reason="auth", wait=False
        )
        handoff_id = str(request["handoff_id"])
        await harness.coordinator.cancel(handoff_id=handoff_id)
        handoff = harness.coordinator._handoffs[handoff_id]  # noqa: SLF001
        handoff.timer_handle = harness.timer.schedule(5_000, lambda: None)
        harness.coordinator.close()
        assert handoff.timer_handle is None
    finally:
        await harness.sessions.close_all()


async def test_drop_clears_active_and_last_session_maps() -> None:
    harness = await make_harness()
    try:
        request = await harness.coordinator.request(
            session_id=harness.session.session_id, reason="auth", wait=False
        )
        handoff_id = str(request["handoff_id"])
        await harness.coordinator.cancel(handoff_id=handoff_id)
        handoff = harness.coordinator._handoffs[handoff_id]  # noqa: SLF001
        harness.coordinator._active_by_session[  # noqa: SLF001
            harness.session.session_id
        ] = handoff_id
        harness.coordinator._last_by_session[  # noqa: SLF001
            harness.session.session_id
        ] = handoff_id
        dropped = harness.coordinator._drop(handoff)  # noqa: SLF001
        assert dropped == handoff_id
        assert handoff_id not in harness.coordinator._handoffs  # noqa: SLF001
        assert harness.session.session_id not in harness.coordinator._active_by_session  # noqa: SLF001
        assert harness.session.session_id not in harness.coordinator._last_by_session  # noqa: SLF001
    finally:
        harness.coordinator.close()
        await harness.sessions.close_all()
