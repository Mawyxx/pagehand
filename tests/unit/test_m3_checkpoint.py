"""M3-S2 — checkpoint policy, monotonic seq, recovery and session phases."""

from __future__ import annotations

import json

import pytest

from pagehand.adapters.crypto.cipher import AesGcmCipher
from pagehand.adapters.memory.profiles import InMemoryProfileStore
from pagehand.application.audit import AuditLog
from pagehand.application.checkpoint import CheckpointService
from pagehand.application.keys import KeyService
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.state import StateService
from pagehand.domain.checkpoint import (
    CHECKPOINT_EVERY_MS,
    NO_CHECKPOINT_WARNING,
    Checkpoint,
    CheckpointPolicy,
    SessionEvent,
    SessionPhase,
    accept_checkpoint,
    advance,
    decode_checkpoint,
    encode_checkpoint,
    idle_due,
    lifetime_due,
    next_seq,
    pin_deadline,
    terminal,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.state import (
    STATE_VERSION,
    Carrier,
    CarrierState,
    Cookie,
    OriginStorage,
    StorageState,
)
from pagehand.domain.state_payload import StateBudget, compress_state
from pagehand.ports.state import StateRecord
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.state import FakeStateCapture, FakeStateVault


def _state() -> StorageState:
    return StorageState(
        cookies=(Cookie(name="sid", value="v", domain="a.test", path="/", expires=100),),
        origins=(OriginStorage("https://a.test", {"theme": "dark"}, {"tab": "draft"}),),
        idb=CarrierState(Carrier.PERSISTENT, ("db",), ""),
    )


def _profile(store: InMemoryProfileStore) -> str:
    store.ensure(profile_id="p_1", name="work", now_ms=1)
    return "p_1"


def _service(
    clock: FakeClock | None = None,
    *,
    capture: FakeStateCapture | None = None,
    vault: FakeStateVault | None = None,
    budget: StateBudget | None = None,
) -> tuple[StateService, FakeClock, FakeStateVault, FakeStateCapture]:
    resolved = clock or FakeClock()
    store = InMemoryProfileStore()
    profile_id = _profile(store)
    keys = KeyService(FakeKeyBackend(), store)
    capture = capture or FakeStateCapture(_state())
    vault = vault or FakeStateVault()
    service = StateService(
        capture,
        vault,
        AesGcmCipher(),
        keys,
        resolved,
        budget=budget,
    )
    assert profile_id == "p_1"
    return service, resolved, vault, capture


async def _session(
    clock: FakeClock, *, context_mode: str = "ephemeral", max_lifetime_ms: int = 0
) -> tuple[SessionRegistry, object]:
    registry = SessionRegistry(
        FakeBrowserDriver(FakePage(url="https://a.test/")), clock, SeqIdGenerator()
    )
    session = await registry.open(
        profile_id="p_1", context_mode=context_mode, max_lifetime_ms=max_lifetime_ms
    )
    return registry, session


def test_t300_policy_is_pure_actions_or_time() -> None:
    policy = CheckpointPolicy()
    assert policy.should_checkpoint(9, 0) is False
    assert policy.should_checkpoint(10, 0) is True
    assert policy.should_checkpoint(0, CHECKPOINT_EVERY_MS) is True
    assert policy.should_checkpoint(0, 0, forced=True) is True
    with pytest.raises(PageHandError) as exc:
        CheckpointPolicy(every_actions=0)
    assert exc.value.code is ErrorCode.TOOL_ACTION_INVALID
    for kwargs in (
        {"every_ms": 0},
        {"idle_ms": -1},
        {"max_lifetime_ms": -1},
        {"pin_ms": 0},
        {"max_pin_ms": 8 * 24 * 60 * 60 * 1_000},
    ):
        with pytest.raises(PageHandError):
            CheckpointPolicy(**kwargs)


def test_t301_seq_is_monotonic_and_stale_is_named() -> None:
    assert next_seq(0) == 1
    assert next_seq(4) == 5
    assert accept_checkpoint(2, 1) == 2
    with pytest.raises(PageHandError) as stale:
        accept_checkpoint(1, 1)
    assert stale.value.code is ErrorCode.STALE_CHECKPOINT
    assert "stale" in stale.value.message


def test_t302_idle_and_lifetime_timers_are_pure() -> None:
    assert idle_due(0, 1_000, 0) is False
    assert idle_due(0, 999, 1_000) is False
    assert idle_due(0, 1_000, 1_000) is True
    assert idle_due(0, 5_000, 1_000, pinned_until_ms=6_000) is False
    assert lifetime_due(0, 5_000, 0) is False
    assert lifetime_due(0, 5_000, 5_000) is True
    assert pin_deadline(100, 50) == 150
    with pytest.raises(PageHandError) as exc:
        pin_deadline(100, 0)
    assert exc.value.code is ErrorCode.TOOL_ACTION_INVALID
    with pytest.raises(PageHandError):
        pin_deadline(100, 8 * 24 * 60 * 60 * 1_000)


def test_t303_session_phase_graph_is_closed_except_explicit_edges() -> None:
    assert advance(SessionPhase.ACTIVE, SessionEvent.SUSPEND) is SessionPhase.SUSPENDED
    assert advance(SessionPhase.SUSPENDED, SessionEvent.RESUME) is SessionPhase.ACTIVE
    assert advance(SessionPhase.EXPIRED, SessionEvent.RESUME) is SessionPhase.ACTIVE
    assert terminal(SessionPhase.CLOSED) is True
    assert terminal(SessionPhase.ACTIVE) is False
    with pytest.raises(PageHandError) as exc:
        advance(SessionPhase.CLOSED, SessionEvent.SUSPEND)
    assert exc.value.code is ErrorCode.SESSION_BUSY
    with pytest.raises(PageHandError):
        advance(SessionPhase.ACTIVE, SessionEvent.RESUME)


def test_t304_checkpoint_envelope_round_trip_and_version_guard() -> None:
    meta = Checkpoint(seq=3, at_ms=50, last_url="https://a.test/x", tabs=("https://a.test/x",))
    blob = encode_checkpoint(meta, _state())
    decoded, state = decode_checkpoint(blob)
    assert decoded.seq == 3
    assert decoded.last_url == "https://a.test/x"
    assert decoded.tabs == ("https://a.test/x",)
    assert decoded.bytes == len(blob)
    assert state.cookies[0].name == "sid"
    assert "tab" not in json.dumps({"x": state.origins[0].session})

    payload = {
        "checkpoint": {
            "seq": 1,
            "at_ms": 1,
            "last_url": "",
            "tabs": [],
            "consistent": True,
            "version": 99,
        }
    }
    with pytest.raises(PageHandError) as version:
        decode_checkpoint(compress_state(json.dumps(payload).encode()))
    assert version.value.code is ErrorCode.STATE_VERSION_UNSUPPORTED


def test_t305_checkpoint_envelope_rejects_malformed_payloads() -> None:
    with pytest.raises(PageHandError) as not_json:
        decode_checkpoint(compress_state(b"not json"))
    assert not_json.value.code is ErrorCode.STATE_CORRUPT
    with pytest.raises(PageHandError):
        decode_checkpoint(compress_state(b"[]"))
    with pytest.raises(PageHandError):
        decode_checkpoint(compress_state(b'{"state": {}}'))
    base = {
        "seq": 1,
        "at_ms": 1,
        "last_url": "",
        "tabs": [],
        "consistent": True,
        "version": STATE_VERSION,
    }
    for broken in (
        {**base, "seq": "1"},
        {**base, "seq": True},
        {**base, "at_ms": "1"},
        {**base, "last_url": 4},
        {**base, "tabs": "x"},
        {**base, "consistent": "yes"},
    ):
        with pytest.raises(PageHandError) as exc:
            decode_checkpoint(compress_state(json.dumps({"checkpoint": broken}).encode()))
        assert exc.value.code is ErrorCode.STATE_CORRUPT


async def test_t306_tick_is_explicit_and_resets_counters() -> None:
    service, clock, _vault, capture = _service()
    registry, session = await _session(clock)
    checkpoints = CheckpointService(service, clock)
    session.note_action(clock.now_ms())
    assert await checkpoints.tick(session) is None
    for _ in range(9):
        session.note_action(clock.now_ms())
    checkpoint = await checkpoints.tick(session)
    assert checkpoint is not None
    assert checkpoint.seq == 1
    assert checkpoint.last_url == "https://a.test/"
    assert session.checkpoint_seq == 1
    assert session.actions_since_checkpoint == 0
    assert capture.captures == 1
    clock.advance(CHECKPOINT_EVERY_MS)
    second = await checkpoints.tick(session)
    assert second is not None and second.seq == 2
    assert await CheckpointService(None, clock).tick(session) is None


async def test_t307_failed_write_keeps_previous_seq() -> None:
    failed = FakeStateVault()
    service, clock, _vault, _capture = _service(vault=failed)
    _registry, session = await _session(clock)
    checkpoints = CheckpointService(service, clock)
    failed.fail_on_save = PageHandError(ErrorCode.STATE_WRITE_FAILED, "disk full")
    with pytest.raises(PageHandError) as exc:
        await checkpoints.force(session, now_ms=clock.now_ms())
    assert exc.value.code is ErrorCode.STATE_WRITE_FAILED
    assert session.checkpoint_seq == 0
    failed.fail_on_save = None
    checkpoint = await checkpoints.force(session, now_ms=clock.now_ms())
    assert checkpoint.seq == 1
    assert session.checkpoint_seq == 1


async def test_t308_budget_failure_is_storage_too_large_and_honest() -> None:
    service, clock, _vault, _capture = _service(budget=StateBudget(10))
    _registry, session = await _session(clock)
    checkpoints = CheckpointService(service, clock)
    with pytest.raises(PageHandError) as exc:
        await checkpoints.force(session, now_ms=clock.now_ms())
    assert exc.value.code is ErrorCode.STORAGE_TOO_LARGE
    assert "breakdown" in exc.value.details
    assert session.checkpoint_seq == 0


async def test_t309_recover_restores_last_url_tabs_and_reports_lag() -> None:
    service, clock, _vault, _capture = _service()
    _registry, session = await _session(clock)
    session.tabs = ("https://a.test/one", "https://a.test/two")
    checkpoints = CheckpointService(service, clock)
    await checkpoints.force(session, now_ms=clock.now_ms())
    clock.advance(1_000)
    recovery = checkpoints.recover("p_1", now_ms=clock.now_ms())
    assert recovery is not None
    assert recovery.checkpoint.seq == 1
    assert recovery.checkpoint.tabs == ("https://a.test/one", "https://a.test/two")
    assert recovery.lag_ms == 1_000
    assert recovery.warning == NO_CHECKPOINT_WARNING
    assert recovery.payload()["consistent"] is True
    with pytest.raises(PageHandError) as stale:
        checkpoints.recover("p_1", now_ms=clock.now_ms(), last_seq=1)
    assert stale.value.code is ErrorCode.STALE_CHECKPOINT
    assert checkpoints.recover("absent", now_ms=clock.now_ms()) is None


async def test_t310_version_unsupported_and_tamper_are_named() -> None:
    service, clock, vault, _capture = _service()
    _registry, session = await _session(clock)
    await CheckpointService(service, clock).force(session, now_ms=clock.now_ms())
    record = vault.load("p_1")
    assert record is not None
    vault._rows["p_1"] = StateRecord(  # noqa: SLF001 - tamper oracle
        profile_id=record.profile_id,
        version=99,
        nonce=record.nonce,
        ciphertext=record.ciphertext,
        aad=record.aad,
        updated_ms=record.updated_ms,
    )
    with pytest.raises(PageHandError) as version:
        service.load_checkpoint("p_1", now_ms=clock.now_ms())
    assert version.value.code is ErrorCode.STATE_VERSION_UNSUPPORTED

    vault._rows["p_1"] = StateRecord(  # noqa: SLF001
        profile_id=record.profile_id,
        version=STATE_VERSION,
        nonce=record.nonce,
        ciphertext=b"tampered",
        aad=record.aad,
        updated_ms=record.updated_ms,
    )
    with pytest.raises(PageHandError) as tamper:
        service.load_checkpoint("p_1", now_ms=clock.now_ms())
    assert tamper.value.code is ErrorCode.STATE_CORRUPT

    vault._rows["p_1"] = StateRecord(  # noqa: SLF001
        profile_id=record.profile_id,
        version=STATE_VERSION,
        nonce=record.nonce,
        ciphertext=record.ciphertext,
        aad="wrong",
        updated_ms=record.updated_ms,
    )
    with pytest.raises(PageHandError) as aad:
        service.load_checkpoint("p_1", now_ms=clock.now_ms())
    assert aad.value.code is ErrorCode.STATE_CORRUPT


async def test_t311_prune_is_explicit_and_bumps_seq() -> None:
    service, clock, _vault, _capture = _service()
    _registry, session = await _session(clock)
    checkpoints = CheckpointService(service, clock)
    await checkpoints.force(session, now_ms=clock.now_ms())
    pruned = service.prune(
        "p_1", origins={"https://a.test"}, carriers={"idb"}, now_ms=clock.now_ms()
    )
    assert pruned.seq == 2
    loaded = service.load_checkpoint("p_1", now_ms=clock.now_ms())
    assert loaded is not None
    assert loaded.state.origins == ()
    assert loaded.state.idb.carrier is Carrier.UNSUPPORTED
    with pytest.raises(PageHandError) as missing:
        service.prune("absent", now_ms=clock.now_ms())
    assert missing.value.code is ErrorCode.CHECKPOINT_FAILED


async def test_t312_resume_suspends_checkpoints_and_restores() -> None:
    service, clock, _vault, capture = _service()
    registry, session = await _session(clock)
    checkpoints = CheckpointService(service, clock)
    clock.advance(30 * 60 * 1_000)
    suspended = await checkpoints.suspend_idle(registry)
    assert suspended == [session.session_id]
    assert session.phase() is SessionPhase.SUSPENDED
    assert session.checkpoint_seq == 1
    assert session.page.closed is True
    recovery = await checkpoints.resume(registry, session.session_id, now_ms=clock.now_ms())
    assert recovery is not None
    assert session.phase() is SessionPhase.ACTIVE
    assert capture.restored
    assert capture.restored[-1].cookies[0].name == "sid"


async def test_t313_idle_suspend_requires_persistence() -> None:
    clock = FakeClock()
    registry, _session_obj = await _session(clock)
    clock.advance(30 * 60 * 1_000)
    with pytest.raises(PageHandError) as exc:
        await CheckpointService(None, clock).suspend_idle(registry)
    assert exc.value.code is ErrorCode.CHECKPOINT_FAILED
    assert await CheckpointService(None, clock).checkpoint_all(registry, reason="close") == []


async def test_t314_max_lifetime_expires_recoverably() -> None:
    service, clock, _vault, _capture = _service()
    registry, session = await _session(clock, max_lifetime_ms=1_000)
    checkpoints = CheckpointService(service, clock)
    clock.advance(1_000)
    expired = await checkpoints.expire_due(registry)
    assert expired == [session.session_id]
    assert session.phase() is SessionPhase.EXPIRED
    with pytest.raises(PageHandError) as exc:
        registry.get(session.session_id)
    assert exc.value.code is ErrorCode.SESSION_EXPIRED
    assert exc.value.details["recoverable"] is True
    assert exc.value.details["checkpoint_seq"] == 1
    assert exc.value.details["last_url"] == "https://a.test/"
    assert session.checkpoint_seq == 1


async def test_t315_checkpoint_all_saves_live_sessions_and_raises_first_failure() -> None:
    service, clock, vault, _capture = _service()
    registry, session = await _session(clock)
    checkpoints = CheckpointService(service, clock)
    assert await checkpoints.checkpoint_all(registry, reason="close", now_ms=clock.now_ms()) == [
        session.session_id
    ]
    assert session.checkpoint_seq == 1
    vault.fail_on_save = PageHandError(ErrorCode.STATE_WRITE_FAILED, "disk full")
    with pytest.raises(PageHandError) as exc:
        await checkpoints.checkpoint_all(registry, reason="close", now_ms=clock.now_ms())
    assert exc.value.code is ErrorCode.STATE_WRITE_FAILED


async def test_t316_session_pin_touch_and_context_conflict() -> None:
    clock = FakeClock()
    registry, session = await _session(clock)
    registry.pin(session.session_id, 1_000, now_ms=clock.now_ms())
    assert session.pinned_until_ms == clock.now_ms() + 1_000
    assert registry.touch(session.session_id).phase() is SessionPhase.ACTIVE
    with pytest.raises(PageHandError) as exc:
        await registry.open(profile_id="p_1", context_mode="persistent")
    assert exc.value.code is ErrorCode.PROFILE_BUSY
    assert exc.value.details["existing_mode"] == "ephemeral"
    with pytest.raises(PageHandError) as pin:
        registry.pin(session.session_id, 0)
    assert pin.value.code is ErrorCode.TOOL_ACTION_INVALID


def test_t317_disabled_service_paths_are_named() -> None:
    clock = FakeClock()
    disabled = CheckpointService(None, clock)
    assert disabled.enabled is False
    assert disabled.policy.every_actions == 10
    fake = Session(
        session_id="s_1",
        profile_id="p_1",
        owner_id="agent",
        page=FakePage(),
        tab_id="tab_1",
        created_ms=1,
        last_seen_ms=1,
    )
    with pytest.raises(PageHandError) as force:
        __import__("asyncio").run(disabled.force(fake))
    assert force.value.code is ErrorCode.CHECKPOINT_FAILED
    with pytest.raises(PageHandError) as persist:
        __import__("asyncio").run(disabled._persist(fake, now=1, consistent=True))  # noqa: SLF001
    assert persist.value.code is ErrorCode.CHECKPOINT_FAILED
    with pytest.raises(PageHandError) as recover:
        disabled.recover("p_1")
    assert recover.value.code is ErrorCode.CHECKPOINT_FAILED


async def test_t318_resume_without_checkpoint_returns_none() -> None:
    service, clock, _vault, _capture = _service()
    registry, session = await _session(clock)
    checkpoints = CheckpointService(service, clock)
    await registry.suspend(session.session_id)
    assert await checkpoints.resume(registry, session.session_id) is None
    assert session.phase() is SessionPhase.ACTIVE


async def test_t319_expire_due_without_persistence_still_expires() -> None:
    clock = FakeClock()
    registry, session = await _session(clock, max_lifetime_ms=10)
    clock.advance(10)
    expired = await CheckpointService(None, clock).expire_due(registry)
    assert expired == [session.session_id]
    assert session.phase() is SessionPhase.EXPIRED
    assert session.checkpoint_seq == 0


async def test_t320_checkpoint_all_collects_more_than_one_failure() -> None:
    service, clock, vault, _capture = _service()
    registry = SessionRegistry(
        FakeBrowserDriver(FakePage(url="https://a.test/")), clock, SeqIdGenerator()
    )
    await registry.open(profile_id="p_1")
    await registry.open(profile_id="p_2")
    vault.fail_on_save = PageHandError(ErrorCode.STATE_WRITE_FAILED, "disk full")
    with pytest.raises(PageHandError) as exc:
        await CheckpointService(service, clock).checkpoint_all(
            registry, reason="close", now_ms=clock.now_ms()
        )
    assert exc.value.code is ErrorCode.STATE_WRITE_FAILED


async def test_t321_state_delete_and_non_key_cipher_failure() -> None:
    service, clock, vault, _capture = _service()
    _registry, session = await _session(clock)
    await CheckpointService(service, clock).force(session, now_ms=clock.now_ms())

    class _BrokenOpen:
        def seal(self, key: bytes, plaintext: bytes, *, aad: bytes) -> tuple[bytes, bytes]:
            raise PageHandError(ErrorCode.CONFIG_INVALID, "seal disabled")

        def open(self, key: bytes, nonce: bytes, ciphertext: bytes, *, aad: bytes) -> bytes:
            raise PageHandError(ErrorCode.CONFIG_INVALID, "open disabled")

    service._cipher = _BrokenOpen()  # noqa: SLF001 - cipher failure oracle
    with pytest.raises(PageHandError) as exc:
        service.load_checkpoint("p_1", now_ms=clock.now_ms())
    assert exc.value.code is ErrorCode.CONFIG_INVALID
    service.delete("p_1")
    assert vault.load("p_1") is None
    assert vault.deletes == 1


async def test_t322_disabled_resume_is_named() -> None:
    clock = FakeClock()
    registry, session = await _session(clock)
    with pytest.raises(PageHandError) as exc:
        await CheckpointService(None, clock).resume(registry, session.session_id)
    assert exc.value.code is ErrorCode.CHECKPOINT_FAILED


async def test_t323_session_idle_touch_closed_close_audit_and_lease_view() -> None:
    clock = FakeClock()
    audit = AuditLog()
    registry = SessionRegistry(
        FakeBrowserDriver(FakePage(url="https://a.test/")),
        clock,
        SeqIdGenerator(),
        audit=audit,
    )
    session = await registry.open(profile_id="p_1")
    session.state = SessionPhase.IDLE.value
    registry.touch(session.session_id)
    assert session.phase() is SessionPhase.ACTIVE
    registry.pin(session.session_id, 1_000, now_ms=clock.now_ms())
    assert audit.tail(1)[0]["action"] == "pin"
    session.state = SessionPhase.CLOSED.value
    closed = await registry.close(session.session_id)
    assert closed.phase() is SessionPhase.CLOSED
    assert registry.leases() is None


def test_t324_in_memory_vault_lifecycle() -> None:
    from pagehand.adapters.memory.state import InMemoryStateVault

    vault = InMemoryStateVault()
    assert vault.load("p_1") is None
    record = vault.save(
        profile_id="p_1",
        version=1,
        nonce=b"n" * 12,
        ciphertext=b"c",
        aad="aad",
        now_ms=1,
    )
    assert vault.load("p_1") == record
    assert vault.stats() == {"states": 1}
    vault.delete("p_1")
    assert vault.stats() == {"states": 0}
    vault.close()
