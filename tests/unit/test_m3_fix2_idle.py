"""M3-FIX2 — busy predicates: lease in-flight, task claim and live job."""

from __future__ import annotations

import pytest

from pagehand.application.job_store import JobStore
from pagehand.application.leases import LeaseRegistry
from pagehand.application.session import SessionRegistry
from pagehand.application.task_store import TaskStore
from pagehand.domain.errors import ErrorCode, PageHandError
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator


def _registry(clock: FakeClock, ids: SeqIdGenerator) -> SessionRegistry:
    return SessionRegistry(FakeBrowserDriver(FakePage(url="https://a.test/")), clock, ids)


async def test_idle_candidate_predicate_covers_lease_and_task_sources() -> None:
    clock = FakeClock()
    ids = SeqIdGenerator()
    leases = LeaseRegistry(clock, ids)
    registry = _registry(clock, ids)
    registry._leases = leases  # noqa: SLF001 - the registry owns the optional lease source
    session = await registry.open(profile_id="p1")
    now = clock.now_ms()

    assert registry.is_busy(session) is False
    assert registry.idle_candidates(now) == []

    session.in_flight = 1
    assert registry.is_busy(session) is True
    session.in_flight = 0

    lease = leases.acquire(session_id=session.session_id, owner_id=session.owner_id)
    leases.begin_action(session.session_id, session.owner_id)
    assert registry.is_busy(session) is True
    leases.end_action(session.session_id)
    leases.release(lease.lease_id)
    assert registry.is_busy(session) is False

    registry.set_busy_probe(lambda session_id: session_id == session.session_id)
    assert registry.is_busy(session) is True
    registry.set_busy_probe(lambda _session_id: False)
    assert registry.is_busy(session) is False
    registry.set_busy_probe(None)
    assert registry.is_busy(session) is False


async def test_task_store_reports_writer_claim_and_live_task() -> None:
    clock = FakeClock()
    ids = SeqIdGenerator()
    store = TaskStore(ids, clock)
    task = store.start("goal", "s1")

    assert store.is_busy("s1") is True
    store.put(task.finish(clock.now_ms()))
    assert store.is_busy("s1") is False
    assert store.is_busy("other") is False

    store.claim("s2", task.task_id)
    assert store.is_busy("s2") is True
    store.release("s2")
    assert store.is_busy("s2") is False


async def test_suspend_refuses_a_busy_session() -> None:
    clock = FakeClock()
    ids = SeqIdGenerator()
    registry = _registry(clock, ids)
    session = await registry.open(profile_id="p1")
    session.in_flight = 1
    with pytest.raises(PageHandError) as busy:
        await registry.suspend(session.session_id)
    assert busy.value.code is ErrorCode.SESSION_BUSY
    session.in_flight = 0
    suspended = await registry.suspend(session.session_id)
    assert suspended.phase().value == "suspended"


def test_job_store_reports_only_non_terminal_jobs() -> None:
    clock = FakeClock()
    ids = SeqIdGenerator()
    store = JobStore(ids, clock)
    job = store.create("noop", "s1", 0)

    assert store.is_busy("s1") is True
    assert store.is_busy("s2") is False
    store.put(job.running(clock.now_ms()))
    job = store.list("s1")[0]
    store.put(job.finish({"ok": True}, clock.now_ms()))
    assert store.is_busy("s1") is False
