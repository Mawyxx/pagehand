"""M3-S4 — handoff edge branches: admin, terminal races and cleanup."""

from __future__ import annotations

import asyncio
import json

import pytest

from pagehand.application.handoff_result import navigation_payload, snapshot_payload
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.handoff import ConsoleOpen
from tests.unit.test_m3_handoff import make_harness


def _code(exc: PageHandError) -> ErrorCode:
    return exc.code


class _NoFragmentConsole:
    def open(self, spec: object, *, handoff_token: str, resume_token: str) -> ConsoleOpen:
        del spec, handoff_token, resume_token
        return ConsoleOpen("http://127.0.0.1:1/console?token=leak", "url_fallback")

    def close(self, handoff_id: str) -> None:
        del handoff_id


async def test_handle_rejects_unknown_action_and_bad_argument_types() -> None:
    h = await make_harness()
    with pytest.raises(PageHandError) as unknown:
        await h.coordinator.handle("bogus", {})
    assert _code(unknown.value) is ErrorCode.TOOL_ACTION_INVALID
    with pytest.raises(PageHandError) as missing:
        await h.coordinator.handle("request", {})
    assert _code(missing.value) is ErrorCode.TOOL_ACTION_INVALID
    for key, value in (("timeout_ms", "x"), ("wait", "yes"), ("attach", "yes")):
        args = {"session_id": h.session.session_id, key: value}
        with pytest.raises(PageHandError) as bad:
            await h.coordinator.handle("request", args)
        assert _code(bad.value) is ErrorCode.TOOL_ACTION_INVALID
    with pytest.raises(PageHandError) as bad_attach:
        await h.coordinator.handle("attach", {"handoff_id": "h_x", "wait": "yes"})
    assert _code(bad_attach.value) is ErrorCode.TOOL_ACTION_INVALID


async def test_request_on_closed_session_and_console_without_fragment() -> None:
    h = await make_harness()
    h.sessions.expire(h.session.session_id)
    with pytest.raises(PageHandError) as closed:
        await h.coordinator.request(session_id=h.session.session_id, wait=False)
    assert _code(closed.value) is ErrorCode.SESSION_NOT_FOUND

    other = await make_harness()
    other.coordinator._console = _NoFragmentConsole()  # noqa: SLF001
    with pytest.raises(PageHandError) as denied:
        await other.coordinator.request(session_id=other.session.session_id, wait=False)
    assert _code(denied.value) is ErrorCode.HANDOFF_DENIED
    assert other.session.phase().value == "active"
    assert other.leases.pinned(other.session.session_id) is False


async def test_open_failure_releases_the_lease() -> None:
    h = await make_harness()
    await h.sessions.suspend(h.session.session_id)
    with pytest.raises(PageHandError) as busy:
        await h.coordinator.request(session_id=h.session.session_id, wait=False)
    assert _code(busy.value) is ErrorCode.SESSION_BUSY
    assert h.leases.write_owner(h.session.session_id) is None


async def test_admin_status_events_and_close_an_active_handoff() -> None:
    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff_id = str(request["handoff_id"])
    events = h.coordinator.events(handoff_id=handoff_id)
    assert events["events"]
    assert h.coordinator.events(session_id=h.session.session_id)["events"]
    assert h.coordinator.status(handoff_id=handoff_id)["state"] == "waiting_human"
    assert h.coordinator.status(session_id=h.session.session_id)["handoff_id"] == handoff_id
    h.coordinator.close()
    assert h.coordinator.status(handoff_id=handoff_id)["state"] == "failed"
    assert h.session.phase().value == "paused"


async def test_cancel_abort_fail_and_detach_terminal_branches() -> None:
    h = await make_harness()
    assert (await h.coordinator.cancel())["state"] == "idle"
    with pytest.raises(PageHandError) as missing_abort:
        await h.coordinator.abort("h_missing")
    assert _code(missing_abort.value) is ErrorCode.HANDOFF_TOKEN_INVALID
    with pytest.raises(PageHandError) as missing_fail:
        await h.coordinator.fail("h_missing", "x")
    assert _code(missing_fail.value) is ErrorCode.HANDOFF_TOKEN_INVALID
    with pytest.raises(PageHandError) as missing_detach:
        h.coordinator.mark_detached("h_missing")
    assert _code(missing_detach.value) is ErrorCode.HANDOFF_TOKEN_INVALID

    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff_id = str(request["handoff_id"])
    with pytest.raises(PageHandError) as wrong_token:
        await h.coordinator.abort(handoff_id, resume_token="wrong")
    assert _code(wrong_token.value) is ErrorCode.HANDOFF_TOKEN_INVALID
    assert (await h.coordinator.fail(handoff_id, "browser crashed"))["failed"] is True
    assert (await h.coordinator.fail(handoff_id, "again"))["failed"] is False
    assert (await h.coordinator.abort(handoff_id))["aborted"] is False
    assert h.coordinator.mark_detached(handoff_id)["state"] == "failed"
    assert (await h.coordinator.cancel(handoff_id=handoff_id))["cancelled"] is False


async def test_timeout_reschedule_late_return_and_snapshot_helpers() -> None:
    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff_id = str(request["handoff_id"])
    h.coordinator._on_timeout(handoff_id)  # type: ignore[attr-defined]
    assert h.timer.pending() >= 1
    h.clock.advance(10_000)
    h.coordinator._on_timeout(handoff_id)  # type: ignore[attr-defined]
    assert h.coordinator.status(handoff_id=handoff_id)["state"] == "timeout"
    h.coordinator._on_timeout(handoff_id)  # type: ignore[attr-defined]
    h.clock.advance(10_000)
    with pytest.raises(PageHandError) as expired:
        await h.coordinator.return_control(h.console.resume_token(handoff_id))
    assert _code(expired.value) is ErrorCode.HANDOFF_RESULT_EXPIRED
    assert snapshot_payload(None)["snapshot_id"] is None
    assert snapshot_payload(None, "closed")["error"] == "closed"
    assert navigation_payload(None) is None


async def test_attach_unknown_wait_false_and_empty_token() -> None:
    h = await make_harness()
    with pytest.raises(PageHandError) as unknown:
        await h.coordinator.attach("h_unknown")
    assert _code(unknown.value) is ErrorCode.HANDOFF_RESULT_EXPIRED
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff_id = str(request["handoff_id"])
    assert (await h.coordinator.attach(handoff_id, wait=False))["handoff_id"] == handoff_id
    assert h.coordinator._by_resume_token("") is None  # type: ignore[attr-defined]
    await h.coordinator.cancel(handoff_id=handoff_id)


async def test_snapshot_failures_and_failed_builder_branches() -> None:
    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff_id = str(request["handoff_id"])
    handoff = h.coordinator._handoffs[handoff_id]  # type: ignore[attr-defined]
    await h.sessions.close(h.session.session_id)
    await h.coordinator._ensure_snapshot(handoff)  # type: ignore[attr-defined]
    assert handoff.snapshot is not None and handoff.snapshot["error"] == "session_closed"

    class _BrokenSnapshots:
        def last_model_for(self, session: object) -> None:
            del session

        async def observe(self, session: object, *, refresh: bool = False) -> None:
            del session, refresh
            raise PageHandError(ErrorCode.PAGE_SNAPSHOT_FAILED, "snapshot down")

    other = await make_harness()
    request = await other.coordinator.request(session_id=other.session.session_id, wait=False)
    handoff = other.coordinator._handoffs[str(request["handoff_id"])]  # type: ignore[attr-defined]
    other.coordinator._snapshots = _BrokenSnapshots()  # type: ignore[assignment]
    await other.coordinator._ensure_snapshot(handoff)  # type: ignore[attr-defined]
    assert handoff.snapshot is not None
    assert handoff.snapshot["error"] == ErrorCode.PAGE_SNAPSHOT_FAILED.value
    assert other.coordinator._failed(handoff, None).details["state"] == "paused"  # type: ignore[attr-defined]
    handoff.last_error = "boom"
    assert "boom" in json.dumps(other.coordinator._terminal_error(handoff).details)  # type: ignore[attr-defined]
    await other.coordinator.cancel(handoff_id=handoff.spec.handoff_id)


async def test_checkpoint_cancelled_marks_failed_and_paused() -> None:
    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff_id = str(request["handoff_id"])
    h.checkpoints.fail = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await h.coordinator.return_control(h.console.resume_token(handoff_id))
    assert h.coordinator.status(handoff_id=handoff_id)["state"] == "failed"
    assert h.session.phase().value == "paused"


async def test_note_and_checklist_bounds_are_named() -> None:
    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff_id = str(request["handoff_id"])
    with pytest.raises(PageHandError) as note:
        await h.coordinator.return_control(h.console.resume_token(handoff_id), note="x" * 3_000)
    assert _code(note.value) is ErrorCode.TOOL_ACTION_INVALID
    with pytest.raises(PageHandError) as checklist:
        await h.coordinator.return_control(
            h.console.resume_token(handoff_id), checklist=[True, False]
        )
    assert _code(checklist.value) is ErrorCode.TOOL_ACTION_INVALID
    assert h.session.phase().value == "paused"


async def test_abort_open_when_session_was_already_paused() -> None:
    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff_id = str(request["handoff_id"])
    h.clock.advance(10_000)
    h.timer.fire()
    assert h.session.phase().value == "paused"
    h.coordinator._console = _NoFragmentConsole()  # noqa: SLF001
    with pytest.raises(PageHandError) as denied:
        await h.coordinator.request(session_id=h.session.session_id, wait=False)
    assert _code(denied.value) is ErrorCode.HANDOFF_DENIED
    assert h.session.phase().value == "paused"
    assert h.coordinator.status(handoff_id=handoff_id)["state"] == "timeout"


async def test_expire_claim_and_admin_private_branches() -> None:
    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff = h.coordinator._handoffs[str(request["handoff_id"])]  # type: ignore[attr-defined]
    expired = await h.coordinator.expire(now_ms=h.clock.now_ms() + 10_000)
    assert expired == [handoff.spec.handoff_id]
    assert h.coordinator._claim(handoff) is False  # type: ignore[attr-defined]
    handoff.timer_handle = 99
    h.coordinator.close()
    assert h.timer.pending() == 0

    h.coordinator._audit = None  # noqa: SLF001
    second = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    await h.coordinator.cancel(handoff_id=str(second["handoff_id"]))


async def test_return_before_timer_and_second_return_race() -> None:
    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff_id = str(request["handoff_id"])
    token = h.console.resume_token(handoff_id)
    h.clock.advance(10_000)
    with pytest.raises(PageHandError) as late:
        await h.coordinator.return_control(token)
    assert _code(late.value) is ErrorCode.HANDOFF_TIMEOUT

    other = await make_harness()
    request = await other.coordinator.request(session_id=other.session.session_id, wait=False)
    handoff_id = str(request["handoff_id"])
    token = other.console.resume_token(handoff_id)
    other.checkpoints.gate = asyncio.Event()
    first = asyncio.create_task(other.coordinator.return_control(token))
    await other.checkpoints.started.wait()
    with pytest.raises(PageHandError) as second:
        await other.coordinator.return_control(token)
    assert _code(second.value) is ErrorCode.HANDOFF_TOKEN_INVALID
    cancelled = await other.coordinator.cancel(handoff_id=handoff_id)
    assert cancelled["cancelled"] is False
    other.checkpoints.gate.set()
    await first


async def test_attach_joins_a_waiting_call() -> None:
    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff_id = str(request["handoff_id"])
    attached = asyncio.create_task(h.coordinator.attach(handoff_id))
    await asyncio.sleep(0)
    payload = await h.coordinator.return_control(h.console.resume_token(handoff_id))
    assert await attached == payload


def test_navigation_payload_and_arg_helpers() -> None:
    from pagehand.domain.model import Navigation

    navigation = Navigation(
        navigation_id="nav_1",
        from_url="https://a.test/",
        to_url="https://b.test/",
        status=200,
        duration_ms=1,
    )
    assert navigation_payload(navigation)["navigation_id"] == "nav_1"
    from pagehand.application.handoff_support import _checked, _note, _opt_bool, _opt_int, _opt_str

    assert _opt_str({"x": "v"}, "x") == "v"
    assert _opt_int({"x": 3}, "x") == 3
    assert _opt_bool({}, "x", True) is True
    assert _note(None) == ""
    assert _checked(None, ("a",)) == (False,)


def test_peek_reraises_unexpected_errors() -> None:
    class _Broken:
        def peek(self, session_id: str) -> object:
            del session_id
            raise PageHandError(ErrorCode.CONFIG_INVALID, "broken")

    from pagehand.application.handoff_support import HandoffSupportMixin

    class _Probe(HandoffSupportMixin):
        _sessions = _Broken()

    with pytest.raises(PageHandError) as broken:
        _Probe()._peek("s_1")  # type: ignore[attr-defined]
    assert _code(broken.value) is ErrorCode.CONFIG_INVALID
