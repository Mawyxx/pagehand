"""M3-S2 — read/write leases, TTL, heartbeat, pin and audited force."""

from __future__ import annotations

import pytest

from pagehand.application.audit import AuditLog
from pagehand.application.leases import LeaseRegistry
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.lease import MAX_TTL_MS, READ_TTL_MS, WRITE_TTL_MS, LeaseMode, lease_ttl
from tests.fakes.clock import FakeClock, SeqIdGenerator


def _registry(clock: FakeClock | None = None) -> tuple[LeaseRegistry, FakeClock, AuditLog]:
    resolved = clock or FakeClock()
    audit = AuditLog()
    return LeaseRegistry(resolved, SeqIdGenerator(), audit=audit), resolved, audit


def test_t386_readers_coexist_one_writer() -> None:
    registry, clock, _audit = _registry()
    first = registry.acquire(session_id="s_1", owner_id="reader-a", mode="read")
    second = registry.acquire(session_id="s_1", owner_id="reader-b", mode="read")
    assert first.mode is LeaseMode.READ
    assert first.lease_id != second.lease_id
    assert len(registry.view("s_1")) == 2
    writer = registry.acquire(session_id="s_1", owner_id="writer", mode="write")
    assert registry.write_owner("s_1") == "writer"
    assert writer.expires_ms == clock.now_ms() + WRITE_TTL_MS
    with pytest.raises(PageHandError) as exc:
        registry.acquire(session_id="s_1", owner_id="other", mode="write")
    assert exc.value.code is ErrorCode.SESSION_LEASED
    assert exc.value.details["owner"] == "writer"
    assert exc.value.details["expires_at"] == writer.expires_ms


def test_t387_same_owner_write_is_idempotent_renewal() -> None:
    registry, clock, _audit = _registry()
    first = registry.acquire(session_id="s_1", owner_id="writer", mode="write")
    clock.advance(1_000)
    again = registry.acquire(session_id="s_1", owner_id="writer", mode="write")
    assert again.lease_id == first.lease_id
    assert again.expires_ms > first.expires_ms
    assert len([item for item in registry.view("s_1") if item["mode"] == "write"]) == 1


def test_t388_ttl_expiry_is_deterministic_via_fake_clock() -> None:
    registry, clock, _audit = _registry()
    registry.acquire(session_id="s_1", owner_id="writer", mode="write", ttl_ms=1_000)
    clock.advance(999)
    with pytest.raises(PageHandError):
        registry.acquire(session_id="s_1", owner_id="other", mode="write")
    clock.advance(1)
    replacement = registry.acquire(session_id="s_1", owner_id="other", mode="write")
    assert replacement.owner_id == "other"
    assert registry.write_owner("s_1") == "other"


def test_t389_heartbeat_renews_and_expired_heartbeat_is_named() -> None:
    registry, clock, _audit = _registry()
    lease = registry.acquire(session_id="s_1", owner_id="writer", ttl_ms=1_000)
    clock.advance(900)
    renewed = registry.heartbeat(lease.lease_id, ttl_ms=1_000)
    assert renewed.expires_ms == clock.now_ms() + 1_000
    clock.advance(1_001)
    with pytest.raises(PageHandError) as exc:
        registry.heartbeat(lease.lease_id)
    assert exc.value.code is ErrorCode.SESSION_LEASED
    assert "expired" in exc.value.details["reason"]


def test_t390_force_steals_and_is_audited() -> None:
    registry, _clock, audit = _registry()
    registry.acquire(session_id="s_1", owner_id="writer", mode="write")
    forced = registry.acquire(session_id="s_1", owner_id="other", mode="write", force=True)
    assert forced.owner_id == "other"
    record = audit.tail(1)[0]
    assert record["action"] == "force_lease"
    assert record["result"] == "lease_stolen:writer->other"


def test_t391_pin_during_action_blocks_force() -> None:
    registry, clock, _audit = _registry()
    registry.acquire(session_id="s_1", owner_id="writer", mode="write", ttl_ms=1_000)
    pinned = registry.begin_action("s_1", "writer")
    assert registry.in_flight("s_1") == 1
    assert pinned.expires_ms == clock.now_ms() + 1_000
    with pytest.raises(PageHandError) as exc:
        registry.acquire(session_id="s_1", owner_id="other", mode="write", force=True)
    assert exc.value.code is ErrorCode.SESSION_BUSY
    assert exc.value.details["in_flight"] == 1
    released = registry.end_action("s_1")
    assert released.lease_id == pinned.lease_id
    assert registry.in_flight("s_1") == 0
    stolen = registry.acquire(session_id="s_1", owner_id="other", mode="write", force=True)
    assert stolen.owner_id == "other"


def test_t392_action_requires_the_live_write_lease() -> None:
    registry, clock, _audit = _registry()
    with pytest.raises(PageHandError) as missing:
        registry.begin_action("s_1", "writer")
    assert missing.value.code is ErrorCode.SESSION_LEASED
    registry.acquire(session_id="s_1", owner_id="writer", mode="write", ttl_ms=1_000)
    with pytest.raises(PageHandError) as wrong:
        registry.begin_action("s_1", "other")
    assert wrong.value.code is ErrorCode.SESSION_LEASED
    clock.advance(1_000)
    with pytest.raises(PageHandError):
        registry.begin_action("s_1", "writer")
    with pytest.raises(PageHandError) as no_lease:
        registry.end_action("s_2")
    assert no_lease.value.code is ErrorCode.SESSION_LEASED


def test_t393_release_and_unknown_lease() -> None:
    registry, _clock, _audit = _registry()
    lease = registry.acquire(session_id="s_1", owner_id="reader", mode="read")
    released = registry.release(lease.lease_id)
    assert released.lease_id == lease.lease_id
    assert registry.view("s_1") == []
    with pytest.raises(PageHandError) as exc:
        registry.release(lease.lease_id)
    assert exc.value.code is ErrorCode.SESSION_LEASED


def test_t394_ttl_and_owner_bounds() -> None:
    assert lease_ttl(None, READ_TTL_MS) == READ_TTL_MS
    assert lease_ttl(1_000, READ_TTL_MS) == 1_000
    with pytest.raises(PageHandError) as exc:
        lease_ttl(0, READ_TTL_MS)
    assert exc.value.code is ErrorCode.TOOL_ACTION_INVALID
    with pytest.raises(PageHandError):
        lease_ttl(MAX_TTL_MS + 1, READ_TTL_MS)
    with pytest.raises(PageHandError):
        lease_ttl(True, READ_TTL_MS)  # type: ignore[arg-type]
    registry, _clock, _audit = _registry()
    with pytest.raises(PageHandError):
        registry.acquire(session_id="", owner_id="writer")
    with pytest.raises(PageHandError):
        registry.acquire(session_id="s_1", owner_id="  ")
    with pytest.raises(PageHandError):
        registry.acquire(session_id="s_1", owner_id="writer", mode="admin")


def test_t395_many_readers_one_writer_state_is_observable() -> None:
    registry, _clock, _audit = _registry()
    registry.acquire(session_id="s_1", owner_id="a", mode="read")
    registry.acquire(session_id="s_1", owner_id="b", mode="read")
    registry.acquire(session_id="s_1", owner_id="w", mode="write")
    view = registry.view("s_1")
    assert len(view) == 3
    assert [item["mode"] for item in view] == ["read", "read", "write"]
    assert registry.write_owner("absent") is None


def test_t396_nested_actions_and_read_heartbeat() -> None:
    registry, clock, _audit = _registry()
    registry.acquire(session_id="s_1", owner_id="writer", mode="write", ttl_ms=1_000)
    registry.begin_action("s_1", "writer")
    registry.begin_action("s_1", "writer")
    assert registry.in_flight("s_1") == 2
    registry.end_action("s_1")
    assert registry.in_flight("s_1") == 1
    registry.end_action("s_1")
    assert registry.in_flight("s_1") == 0
    first = registry.acquire(session_id="s_1", owner_id="a", mode="read", ttl_ms=1_000)
    second = registry.acquire(session_id="s_1", owner_id="b", mode="read", ttl_ms=1_000)
    clock.advance(100)
    renewed = registry.heartbeat(second.lease_id)
    assert renewed.lease_id == second.lease_id
    assert registry.release(first.lease_id).lease_id == first.lease_id
    clock.advance(2_000)
    registry.acquire(session_id="s_1", owner_id="c", mode="read")
    assert [item["owner_id"] for item in registry.view("s_1")] == ["c"]


def test_t397_force_without_audit_log_is_silent_but_enforced() -> None:
    clock = FakeClock()
    registry = LeaseRegistry(clock, SeqIdGenerator())
    registry.acquire(session_id="s_1", owner_id="writer", mode="write")
    stolen = registry.acquire(session_id="s_1", owner_id="other", mode="write", force=True)
    assert stolen.owner_id == "other"
