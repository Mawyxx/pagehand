"""M3-FIX1 — handoff terminal replay, done-future and claimed-timeout edges."""

from __future__ import annotations

import asyncio

import pytest

from pagehand.domain.errors import ErrorCode, PageHandError
from tests.unit.test_m3_handoff import make_harness


def _code(exc: PageHandError) -> ErrorCode:
    return exc.code


async def test_completed_token_replay_and_completed_without_result() -> None:
    from pagehand.domain.handoff import HandoffState

    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff_id = str(request["handoff_id"])
    token = h.console.resume_token(handoff_id)
    await h.coordinator.return_control(token)
    handoff = h.coordinator._handoffs[handoff_id]  # noqa: SLF001
    h.coordinator._resume_tokens[handoff.resume_digest] = handoff_id  # noqa: SLF001
    with pytest.raises(PageHandError) as replay:
        await h.coordinator.return_control(token)
    assert _code(replay.value) is ErrorCode.HANDOFF_TOKEN_INVALID

    handoff.future = asyncio.get_running_loop().create_future()
    handoff.future.set_result(HandoffState.COMPLETED)
    handoff.result = None
    with pytest.raises(PageHandError):
        await h.coordinator._wait(handoff)  # noqa: SLF001


async def test_finish_after_a_done_future_and_timeout_of_a_claimed_handoff() -> None:
    from pagehand.domain.handoff import HandoffState

    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff_id = str(request["handoff_id"])
    handoff = h.coordinator._handoffs[handoff_id]  # noqa: SLF001
    handoff.future.set_result(HandoffState.COMPLETED)
    h.coordinator._finish(handoff, HandoffState.FAILED)  # noqa: SLF001
    assert handoff.state is HandoffState.FAILED

    other = await make_harness()
    second = await other.coordinator.request(session_id=other.session.session_id, wait=False)
    claimed = other.coordinator._handoffs[str(second["handoff_id"])]  # noqa: SLF001
    claimed.claimed = True
    other.coordinator._on_timeout(claimed.spec.handoff_id)  # noqa: SLF001
    early = await other.coordinator.expire(now_ms=claimed.spec.expires_ms - 1)
    assert early == []
    expired = await other.coordinator.expire(now_ms=claimed.spec.expires_ms + 1)
    assert expired == []
    assert claimed.state is HandoffState.WAITING_HUMAN

    fresh = await make_harness()
    await fresh.coordinator.request(session_id=fresh.session.session_id, wait=False)
    assert await fresh.coordinator.expire(now_ms=0) == []


async def test_wait_cancellation_skips_detach_for_a_terminal_handoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pagehand.application import handoff_return
    from pagehand.domain.handoff import HandoffState

    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff = h.coordinator._handoffs[str(request["handoff_id"])]  # noqa: SLF001
    handoff.state = HandoffState.FAILED

    async def cancel(_future: object) -> object:
        raise asyncio.CancelledError

    monkeypatch.setattr(handoff_return.asyncio, "shield", cancel)
    with pytest.raises(asyncio.CancelledError):
        await h.coordinator._wait(handoff)  # noqa: SLF001
    assert handoff.state is HandoffState.FAILED
