"""M3-S4 — pure handoff policy, egress classification and epoch edge cases."""

from __future__ import annotations

import asyncio
import json

import pytest

from pagehand.application.audit import AuditLog
from pagehand.application.dispatch import DispatchLedger
from pagehand.application.egress import EgressGuard
from pagehand.application.leases import LeaseRegistry
from pagehand.application.session import SessionRegistry
from pagehand.domain.auth_epoch import AuthEpochGuard
from pagehand.domain.checkpoint import decode_checkpoint
from pagehand.domain.dispatch import DispatchConflict, DispatchRecord
from pagehand.domain.egress import (
    EgressTarget,
    address_denied,
    deny_literal,
    parse_target,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.handoff import (
    HandoffPolicy,
    HandoffState,
    error_for,
    fragment_token,
    is_loopback_host,
    terminal_error,
    token_is_fragment_only,
)
from pagehand.domain.lease import MAX_TTL_MS
from pagehand.domain.profile import Lifecycle, Profile
from pagehand.domain.state import STATE_VERSION
from pagehand.domain.state_payload import compress_state
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator
from tests.fakes.handoff import FakeTokenSource


def _code(exc: PageHandError) -> ErrorCode:
    return exc.code


def test_handoff_policy_bounds_and_allowlists() -> None:
    with pytest.raises(PageHandError):
        HandoffPolicy(timeout_ms=0)
    with pytest.raises(PageHandError):
        HandoffPolicy(result_ttl_ms=0)
    policy = HandoffPolicy()
    assert policy.timeout(None) == policy.timeout_ms
    assert policy.timeout(10) == 10
    assert policy.result_ttl(None) == policy.result_ttl_ms
    assert policy.result_ttl(10) == 10
    for bad in (0, 10_000_000, True):
        with pytest.raises(PageHandError):
            policy.timeout(bad)  # type: ignore[arg-type]
    assert policy.reason(None) == "manual"
    assert policy.reason("login") == "auth"
    with pytest.raises(PageHandError):
        policy.reason("unknown")
    assert policy.transport(None, allow_remote=False) == "url_fallback"
    with pytest.raises(PageHandError):
        policy.transport("unknown", allow_remote=False)
    with pytest.raises(PageHandError):
        policy.transport("remote_display", allow_remote=False)
    assert policy.transport("remote_display", allow_remote=True) == "remote_display"
    assert policy.instructions(None) == ""
    with pytest.raises(PageHandError):
        policy.instructions("x" * 3_000)
    assert policy.checklist(None) == ()
    assert policy.checklist(["a", "b"]) == ("a", "b")
    with pytest.raises(PageHandError):
        policy.checklist("not-a-list")
    with pytest.raises(PageHandError):
        policy.checklist([""])
    with pytest.raises(PageHandError):
        policy.checklist(["x" * 300])


def test_handoff_state_helpers_and_tokens() -> None:
    assert terminal_error(HandoffState.COMPLETED) is None
    assert terminal_error(HandoffState.TIMEOUT) is ErrorCode.HANDOFF_TIMEOUT
    assert error_for(HandoffState.COMPLETED) is None
    assert error_for(HandoffState.ABORTED).code is ErrorCode.HANDOFF_ABORTED  # type: ignore[union-attr]
    assert is_loopback_host("localhost")
    assert is_loopback_host("[::1]")
    assert is_loopback_host("127.0.0.2")
    assert not is_loopback_host("example.test")
    assert fragment_token("https://x/#token=abc") == "abc"
    assert fragment_token("https://x/") == ""
    assert token_is_fragment_only("https://x/#token=abc", "abc")
    assert not token_is_fragment_only("https://x/?token=abc#token=abc", "abc")
    assert not token_is_fragment_only("https://x/#token=abc", "other")
    assert not token_is_fragment_only("https://x/#token=", "")


def test_egress_parse_target_rejects_edge_inputs() -> None:
    for url in ("", "x" * 3_000):
        with pytest.raises(PageHandError):
            parse_target(url)
    with pytest.raises(PageHandError):
        parse_target("https:///path")  # type: ignore[arg-type]
    with pytest.raises(PageHandError):
        parse_target("https://example.test:bad/")
    with pytest.raises(PageHandError):
        parse_target("https://metadata.google.internal/")
    with pytest.raises(PageHandError):
        parse_target(123)  # type: ignore[arg-type]
    target = parse_target("https://[::1]:8443/")
    assert target.literal_ip == "::1"
    assert deny_literal(target) == "loopback"
    assert deny_literal(parse_target("https://example.test/")) is None


def test_egress_address_classes() -> None:
    assert address_denied("not-an-ip") == "unparseable"
    assert address_denied("169.254.169.254") == "metadata"
    assert address_denied("127.0.0.1") == "loopback"
    assert address_denied("169.254.1.1") == "link_local"
    assert address_denied("fe80::1") == "link_local"
    assert address_denied("10.0.0.1") == "private"
    assert address_denied("224.0.0.1") == "multicast"
    assert address_denied("240.0.0.1") == "reserved"
    assert address_denied("0.0.0.0") == "unspecified"
    assert address_denied("::ffff:127.0.0.1") == "loopback"
    assert address_denied("93.184.216.34") is None


class Resolver:
    def __init__(self, mapping: dict[str, tuple[str, ...]]) -> None:
        self.mapping = mapping

    async def resolve(self, host: str) -> tuple[str, ...]:
        if host == "timeout.test":
            raise TimeoutError
        return self.mapping.get(host, ("93.184.216.34",))


def test_egress_guard_edge_branches() -> None:
    with pytest.raises(PageHandError):
        EgressGuard(Resolver({}), dns_timeout_ms=0)

    async def run() -> None:
        guard = EgressGuard(Resolver({"private.test": ("10.0.0.1",)}), allow_private=True)
        assert await guard.check("http://10.0.0.1/") == "http://10.0.0.1/"
        assert await guard.check("https://private.test/") == "https://private.test/"
        audited = EgressGuard(
            Resolver({"private.test": ("10.0.0.1",)}),
            allow_private=True,
            audit=AuditLog(),
        )
        assert await audited.check("https://private.test/") == "https://private.test/"
        strict = EgressGuard(Resolver({"private.test": ("10.0.0.1",)}))
        with pytest.raises(PageHandError):
            await strict.check("https://private.test/")
        timeout = EgressGuard(Resolver({}), dns_timeout_ms=5)
        with pytest.raises(PageHandError) as exc:
            await timeout.check("https://timeout.test/")
        assert _code(exc.value) is ErrorCode.POLICY_BLOCKED

    asyncio.run(run())


def test_auth_epoch_future_blob_and_rotation_clear() -> None:
    guard = AuthEpochGuard()
    profile = Profile(
        profile_id="p_1",
        name="work",
        lifecycle=Lifecycle.CREATED,
        created_ms=1,
        updated_ms=1,
        auth_epoch=2,
    )
    with pytest.raises(PageHandError) as future:
        guard.assert_blob("p_1", current_epoch=1, blob_epoch=2)
    assert _code(future.value) is ErrorCode.AUTH_STALE
    guard.assert_blob("p_1", current_epoch=2, blob_epoch=2)
    with pytest.raises(PageHandError) as stale:
        guard.assert_blob("p_1", current_epoch=2, blob_epoch=1)
    assert _code(stale.value) is ErrorCode.AUTH_STALE
    guard.rotated("p_1")
    with pytest.raises(PageHandError) as again:
        guard.assert_blob("p_1", current_epoch=2, blob_epoch=1)
    assert _code(again.value) is ErrorCode.AUTH_STALE
    with pytest.raises(PageHandError) as clone:
        guard.assert_cloneable(profile, blob_epoch=2)
    assert _code(clone.value) is ErrorCode.AUTH_CONFLICT
    clean = Profile(
        profile_id="p_2",
        name="clean",
        lifecycle=Lifecycle.CREATED,
        created_ms=1,
        updated_ms=1,
        auth_epoch=0,
    )
    guard.assert_cloneable(clean, blob_epoch=0)


class _ConflictStore:
    def __init__(self, rival: DispatchRecord | None) -> None:
        self.rival = rival
        self.saved = 0

    def load_all(self) -> tuple[DispatchRecord, ...]:
        return ()

    def load_by_key(self, key: str) -> DispatchRecord | None:
        return self.rival

    def save(self, record: DispatchRecord) -> None:
        self.saved += 1
        if self.saved == 1:
            raise PageHandError(
                ErrorCode.IDEMPOTENCY_CONFLICT, "rival", details={"key": record.key}
            )

    def delete(self, dispatch_id: str) -> None:
        del dispatch_id


def test_dispatch_store_conflict_rereads_or_reraises() -> None:
    clock = FakeClock()
    ids = SeqIdGenerator()
    rival = DispatchRecord(
        dispatch_id="d_rival",
        key="k",
        digest="digest",
        session_id="s",
        state="committed",
        outcome="ok",
        dispatched=True,
        revision_before=None,
        revision_after=None,
        diff={},
        created_ms=1,
        updated_ms=1,
    )
    ledger = DispatchLedger(clock, ids, store=_ConflictStore(rival))
    claim = ledger.claim("k", "digest")
    assert claim.record.dispatch_id == "d_rival"
    assert ledger.by_key("k") is rival

    empty = DispatchLedger(clock, ids, store=_ConflictStore(None))
    with pytest.raises(PageHandError) as conflict:
        empty.claim("k", "digest")
    assert _code(conflict.value) is ErrorCode.IDEMPOTENCY_CONFLICT

    class _BadStore(_ConflictStore):
        def save(self, record: DispatchRecord) -> None:
            raise PageHandError(ErrorCode.CONFIG_INVALID, "bad")

    broken = DispatchLedger(clock, ids, store=_BadStore(None))
    with pytest.raises(PageHandError) as bad:
        broken.claim("k", "digest")
    assert _code(bad.value) is ErrorCode.CONFIG_INVALID


def test_session_pause_rejects_suspended_and_unpause_is_idempotent() -> None:
    async def run() -> None:
        clock = FakeClock()
        ids = SeqIdGenerator()
        registry = SessionRegistry(FakeBrowserDriver(FakePage()), clock, ids)
        session = await registry.open(profile_id="p", owner_id="agent")
        registry.pause(session.session_id, handoff_id="h_1")
        registry.unpause(session.session_id)
        assert registry.unpause(session.session_id).handoff_id == ""
        await registry.suspend(session.session_id)
        with pytest.raises(PageHandError) as busy:
            registry.pause(session.session_id, handoff_id="h_2")
        assert _code(busy.value) is ErrorCode.SESSION_BUSY

    asyncio.run(run())


def test_lease_pin_requires_the_live_owner_and_unpin_checks_owner() -> None:
    clock = FakeClock()
    ids = SeqIdGenerator()
    leases = LeaseRegistry(clock, ids)
    with pytest.raises(PageHandError) as missing:
        leases.pin_write("s_1", "agent")
    assert _code(missing.value) is ErrorCode.SESSION_LEASED
    leases.acquire(session_id="s_1", owner_id="agent", mode="write")
    with pytest.raises(PageHandError):
        leases.pin_write("s_1", "other")
    leases.pin_write("s_1", "agent")
    assert leases.unpin_write("s_1", "other") is False
    assert leases.unpin_write("s_1", "agent") is True
    leases.begin_action("s_1", "agent")
    clock.advance(MAX_TTL_MS + 1)
    with pytest.raises(PageHandError) as pinned_action:
        leases.acquire(session_id="s_1", owner_id="other", mode="write")
    assert _code(pinned_action.value) is ErrorCode.SESSION_LEASED
    leases.end_action("s_1")
    stolen = leases.acquire(session_id="s_1", owner_id="other", mode="write", force=True)
    assert stolen.owner_id == "other"


def test_checkpoint_rejects_a_non_integer_auth_epoch() -> None:
    payload = {
        "cookies": [],
        "origins": [],
        "idb": {"carrier": "unsupported"},
        "caches": {"carrier": "unsupported"},
        "checkpoint": {
            "seq": 1,
            "at_ms": 1,
            "last_url": "",
            "tabs": [],
            "consistent": True,
            "version": STATE_VERSION,
            "auth_epoch": "bad",
        },
    }
    blob = compress_state(json.dumps(payload).encode("utf-8"))
    with pytest.raises(PageHandError) as corrupt:
        decode_checkpoint(blob)
    assert _code(corrupt.value) is ErrorCode.STATE_CORRUPT


def test_dispatch_conflict_is_raised_by_the_domain_type() -> None:
    assert issubclass(DispatchConflict, Exception)
    assert FakeTokenSource().digest("x")
    assert isinstance(EgressTarget("u", "https", "h", 443, None), EgressTarget)
