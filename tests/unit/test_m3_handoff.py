"""M3-S4 — handoff FSM, tokens, lease pin, detach/attach and races.

Covers T-312…T-319, T-335…T-339, T-387/388. T-316 is structural here: a page
DOM cannot resolve a handoff; the console-only token is required. Native
console pixels are M7 (url_fallback is the only M3 transport).
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, replace

import pytest

from pagehand.adapters.handoff.loopback import LoopbackConsole
from pagehand.application.audit import AuditLog
from pagehand.application.handoff import HandoffCoordinator
from pagehand.application.leases import LeaseRegistry
from pagehand.application.revision import RevisionService
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.snapshot import SnapshotService
from pagehand.domain.bounds import Bounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.handoff import HandoffPolicy, token_is_fragment_only
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper, SeqIdGenerator
from tests.fakes.extractor import FakeExtractor
from tests.fakes.handoff import (
    FakeCheckpointService,
    FakeConsole,
    FakeTimer,
    FakeTokenSource,
)

TIMEOUT_MS = 1_000
RESULT_TTL_MS = 500


@dataclass
class Harness:
    clock: FakeClock
    ids: SeqIdGenerator
    audit: AuditLog
    leases: LeaseRegistry
    sessions: SessionRegistry
    snapshots: SnapshotService
    checkpoints: FakeCheckpointService
    tokens: FakeTokenSource
    console: FakeConsole
    timer: FakeTimer
    coordinator: HandoffCoordinator
    session: Session


async def make_harness(*, autonomy: str = "assisted", page: FakePage | None = None) -> Harness:
    clock = FakeClock()
    ids = SeqIdGenerator()
    audit = AuditLog()
    leases = LeaseRegistry(clock, ids, audit=audit)
    sessions = SessionRegistry(
        FakeBrowserDriver(page or FakePage(url="https://app.test/")),
        clock,
        ids,
        leases=leases,
        audit=audit,
    )
    snapshots = SnapshotService(
        FakeExtractor(),
        clock,
        ids,
        Bounds(),
        FakeSleeper(clock),
        revisions=RevisionService(),
    )
    checkpoints = FakeCheckpointService()
    tokens = FakeTokenSource()
    console = FakeConsole()
    timer = FakeTimer()
    coordinator = HandoffCoordinator(
        sessions,
        snapshots,
        checkpoints,  # type: ignore[arg-type] - checkpoint port is a structural double
        leases,
        clock,
        ids,
        tokens,
        console,
        timer,
        policy=HandoffPolicy(timeout_ms=TIMEOUT_MS, result_ttl_ms=RESULT_TTL_MS),
        audit=audit,
        autonomy=autonomy,
    )
    session = await sessions.open(profile_id="p1", owner_id="agent")
    return Harness(
        clock,
        ids,
        audit,
        leases,
        sessions,
        snapshots,
        checkpoints,
        tokens,
        console,
        timer,
        coordinator,
        session,
    )


def _code(exc: PageHandError) -> ErrorCode:
    return exc.code


async def test_t312_request_blocks_and_returns_only_a_terminal_result() -> None:
    h = await make_harness()
    task = asyncio.create_task(
        h.coordinator.request(
            session_id=h.session.session_id,
            reason="captcha",
            instructions="solve it",
            checklist=["done"],
            wait=True,
        )
    )
    await h.console.wait_opened()
    assert task.done() is False
    assert h.session.phase().value == "paused"
    with pytest.raises(PageHandError) as paused:
        h.sessions.get(h.session.session_id)
    assert _code(paused.value) is ErrorCode.SESSION_PAUSED
    status = await h.coordinator.handle("status", {"session_id": h.session.session_id})
    assert status["state"] == "waiting_human"
    handoff_id = h.console.requests[0].handoff_id
    payload = await h.coordinator.return_control(
        h.console.resume_token(handoff_id), note="done", checklist=[True]
    )
    assert payload["status"] == "completed"
    assert payload["human_note"] == "done"
    assert payload["snapshot"]["url"].startswith("https://app.test")
    assert payload["checkpoint"]["checkpoint_seq"] == 1
    assert await task == payload
    assert h.session.phase().value == "active"
    assert h.checkpoints.calls == 1


async def test_t314_timeout_resolves_once_and_stays_paused() -> None:
    h = await make_harness()
    task = asyncio.create_task(h.coordinator.request(session_id=h.session.session_id))
    await h.console.wait_opened()
    handoff_id = h.console.requests[0].handoff_id
    token = h.console.resume_token(handoff_id)
    h.clock.advance(TIMEOUT_MS + 1)
    h.timer.fire()
    with pytest.raises(PageHandError) as timeout:
        await task
    assert _code(timeout.value) is ErrorCode.HANDOFF_TIMEOUT
    assert timeout.value.details["state"] == "paused"
    assert h.session.phase().value == "paused"
    status = await h.coordinator.handle("status", {"handoff_id": handoff_id})
    assert status["state"] == "timeout"
    with pytest.raises(PageHandError) as late:
        await h.coordinator.return_control(token, note="too late")
    assert _code(late.value) is ErrorCode.HANDOFF_TIMEOUT


async def test_t315_abort_and_cancel_are_terminal_and_paused() -> None:
    h = await make_harness()
    task = asyncio.create_task(h.coordinator.request(session_id=h.session.session_id))
    await h.console.wait_opened()
    handoff_id = h.console.requests[0].handoff_id
    aborted = await h.coordinator.abort(handoff_id, resume_token=h.console.resume_token(handoff_id))
    assert aborted["aborted"] is True
    with pytest.raises(PageHandError) as abort:
        await task
    assert _code(abort.value) is ErrorCode.HANDOFF_ABORTED
    assert h.session.phase().value == "paused"

    h.console.opened.clear()
    second = asyncio.create_task(h.coordinator.request(session_id=h.session.session_id))
    await h.console.wait_opened()
    second_id = h.console.requests[1].handoff_id
    cancelled = await h.coordinator.cancel(handoff_id=second_id)
    assert cancelled["cancelled"] is True
    with pytest.raises(PageHandError) as cancel:
        await second
    assert _code(cancel.value) is ErrorCode.HANDOFF_CANCELLED
    assert h.session.phase().value == "paused"


async def test_t335_disconnect_detaches_and_attach_returns_stored_result() -> None:
    h = await make_harness()
    task = asyncio.create_task(h.coordinator.request(session_id=h.session.session_id))
    await h.console.wait_opened()
    handoff_id = h.console.requests[0].handoff_id
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    status = await h.coordinator.handle("status", {"handoff_id": handoff_id})
    assert status["state"] == "detached"
    payload = await h.coordinator.return_control(h.console.resume_token(handoff_id))
    assert payload["status"] == "completed"
    attached = await h.coordinator.attach(handoff_id)
    assert attached == payload


async def test_t337_attach_after_result_ttl_is_expired_and_paused() -> None:
    h = await make_harness()
    payload = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff_id = str(payload["handoff_id"])
    h.clock.advance(TIMEOUT_MS + 1)
    h.timer.fire()
    assert h.session.phase().value == "paused"
    h.clock.advance(RESULT_TTL_MS + 1)
    with pytest.raises(PageHandError) as expired:
        await h.coordinator.attach(handoff_id)
    assert _code(expired.value) is ErrorCode.HANDOFF_RESULT_EXPIRED
    assert h.session.phase().value == "paused"


async def test_t338_return_and_timeout_race_resolves_exactly_once() -> None:
    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff_id = str(request["handoff_id"])
    h.checkpoints.gate = asyncio.Event()
    returning = asyncio.create_task(
        h.coordinator.return_control(h.console.resume_token(handoff_id), note="won")
    )
    await h.checkpoints.started.wait()
    expired = await h.coordinator.expire(now_ms=h.clock.now_ms() + TIMEOUT_MS + 1)
    assert expired == []
    h.checkpoints.gate.set()
    payload = await returning
    assert payload["status"] == "completed"
    assert h.session.phase().value == "active"
    assert (await h.coordinator.handle("status", {"handoff_id": handoff_id}))["state"] == (
        "completed"
    )

    other = await make_harness()
    request = await other.coordinator.request(session_id=other.session.session_id, wait=False)
    token = other.console.resume_token(str(request["handoff_id"]))
    other.clock.advance(TIMEOUT_MS + 1)
    other.timer.fire()
    with pytest.raises(PageHandError) as timeout:
        await other.coordinator.return_control(token)
    assert _code(timeout.value) is ErrorCode.HANDOFF_TIMEOUT


async def test_t339_duplicate_is_busy_or_attaches_to_the_same_id() -> None:
    h = await make_harness()
    first = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    with pytest.raises(PageHandError) as busy:
        await h.coordinator.request(session_id=h.session.session_id, wait=False)
    assert _code(busy.value) is ErrorCode.HANDOFF_BUSY
    assert busy.value.details["handoff_id"] == first["handoff_id"]
    assert busy.value.details["attachable"] is True
    joined = await h.coordinator.request(session_id=h.session.session_id, attach=True, wait=False)
    assert joined["handoff_id"] == first["handoff_id"]
    await h.coordinator.cancel(handoff_id=str(first["handoff_id"]))


async def test_t387_handoff_pins_the_write_lease() -> None:
    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    h.clock.advance(20 * 60 * 1_000)
    with pytest.raises(PageHandError) as leased:
        h.leases.acquire(session_id=h.session.session_id, owner_id="other", mode="write")
    assert _code(leased.value) is ErrorCode.SESSION_LEASED
    assert leased.value.details["owner"] == "agent"
    with pytest.raises(PageHandError) as busy:
        h.leases.acquire(
            session_id=h.session.session_id, owner_id="other", mode="write", force=True
        )
    assert _code(busy.value) is ErrorCode.SESSION_BUSY
    await h.coordinator.cancel(handoff_id=str(request["handoff_id"]))
    assert h.leases.pinned(h.session.session_id) is False
    acquired = h.leases.acquire(session_id=h.session.session_id, owner_id="other", mode="write")
    assert acquired.owner_id == "other"


async def test_t388_terminal_handoff_is_recoverable() -> None:
    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    await h.coordinator.cancel(handoff_id=str(request["handoff_id"]))
    assert h.session.phase().value == "paused"
    h.sessions.unpause(h.session.session_id)
    assert h.session.phase().value == "active"
    h.console.opened.clear()
    again = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    assert again["state"] == "waiting_human"
    await h.coordinator.cancel(handoff_id=str(again["handoff_id"]))


async def test_t317_tokens_are_single_use_fragment_bound_and_console_only() -> None:
    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff_id = str(request["handoff_id"])
    token = h.console.handoff_tokens[handoff_id]
    assert token_is_fragment_only(str(request["console_url"]), token)
    assert h.console.resume_tokens[handoff_id] not in json.dumps(request)
    with pytest.raises(PageHandError) as wrong:
        h.coordinator.authorize_console(handoff_id, "wrong")
    assert _code(wrong.value) is ErrorCode.HANDOFF_TOKEN_INVALID
    assert h.coordinator.authorize_console(handoff_id, token)["authorized"] is True
    with pytest.raises(PageHandError) as reused:
        h.coordinator.authorize_console(handoff_id, token)
    assert _code(reused.value) is ErrorCode.HANDOFF_TOKEN_INVALID
    with pytest.raises(PageHandError) as bad_return:
        await h.coordinator.return_control("nope")
    assert _code(bad_return.value) is ErrorCode.HANDOFF_TOKEN_INVALID
    await h.coordinator.return_control(h.console.resume_token(handoff_id))
    with pytest.raises(PageHandError) as replay:
        await h.coordinator.return_control(h.console.resume_token(handoff_id))
    assert _code(replay.value) is ErrorCode.HANDOFF_TOKEN_INVALID


async def test_t316_page_dom_cannot_resolve_a_handoff() -> None:
    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff_id = str(request["handoff_id"])
    # A fake DOM button has no route here; only the console token + checkpoint
    # completes the handoff. Pixel/native spoofing is structural (T-316 -> M7).
    assert "resume_token" not in request
    with pytest.raises(PageHandError) as fake:
        await h.coordinator.return_control("page-button-pressed")
    assert _code(fake.value) is ErrorCode.HANDOFF_TOKEN_INVALID
    assert (await h.coordinator.handle("status", {"handoff_id": handoff_id}))[
        "state"
    ] == "waiting_human"
    assert h.checkpoints.calls == 0
    await h.coordinator.return_control(h.console.resume_token(handoff_id))
    assert h.checkpoints.calls == 1


async def test_t318_remote_transport_requires_tls_and_allowlist() -> None:
    h = await make_harness()
    with pytest.raises(PageHandError) as denied:
        await h.coordinator.request(
            session_id=h.session.session_id, transport="remote_display", wait=False
        )
    assert _code(denied.value) is ErrorCode.HANDOFF_DENIED
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    spec = h.console.requests[0]
    with pytest.raises(PageHandError) as public:
        LoopbackConsole(base_url="http://0.0.0.0:1/console").open(
            spec, handoff_token="t", resume_token="r"
        )
    assert _code(public.value) is ErrorCode.HANDOFF_DENIED
    console = LoopbackConsole(
        remote_base="http://public.test/console",
        allow_remote=True,
        allowlist=("public.test",),
    )
    remote_spec = replace(spec, transport="remote_display")
    with pytest.raises(PageHandError) as tls:
        console.open(remote_spec, handoff_token="t", resume_token="r")
    assert _code(tls.value) is ErrorCode.HANDOFF_DENIED
    secure = LoopbackConsole(
        remote_base="https://public.test/console",
        allow_remote=True,
        allowlist=("public.test",),
    )
    opened = secure.open(remote_spec, handoff_token="t", resume_token="r")
    assert opened.console_url.startswith("https://public.test/console#")
    await h.coordinator.cancel(handoff_id=str(request["handoff_id"]))


async def test_t319_note_content_is_not_audited() -> None:
    h = await make_harness()
    request = await h.coordinator.request(session_id=h.session.session_id, wait=False)
    handoff_id = str(request["handoff_id"])
    note = "password=hunter2"
    await h.coordinator.return_control(h.console.resume_token(handoff_id), note=note)
    audit = json.dumps(h.audit.tail())
    assert note not in audit
    assert "note_len" in audit


async def test_handoff_checkpoint_failure_is_handoff_failed_and_paused() -> None:
    h = await make_harness()
    task = asyncio.create_task(h.coordinator.request(session_id=h.session.session_id))
    await h.console.wait_opened()
    handoff_id = h.console.requests[0].handoff_id
    h.checkpoints.fail = PageHandError(ErrorCode.CHECKPOINT_FAILED, "disk full")
    with pytest.raises(PageHandError) as failed:
        await h.coordinator.return_control(h.console.resume_token(handoff_id))
    assert _code(failed.value) is ErrorCode.HANDOFF_FAILED
    assert failed.value.details["state"] == "paused"
    with pytest.raises(PageHandError) as waiting:
        await task
    assert _code(waiting.value) is ErrorCode.HANDOFF_FAILED
    assert h.session.phase().value == "paused"


async def test_full_autonomy_refuses_handoff_without_blocking() -> None:
    h = await make_harness(autonomy="full")
    with pytest.raises(PageHandError) as disabled:
        await h.coordinator.request(session_id=h.session.session_id, wait=False)
    assert _code(disabled.value) is ErrorCode.HANDOFF_DISABLED
    assert h.session.phase().value == "active"
