"""Locked M3-S2 entries T-393/T-394 — these two tests are mapped in the M3 lock."""

from __future__ import annotations

import pytest

from pagehand.adapters.crypto.cipher import AesGcmCipher
from pagehand.adapters.memory.profiles import InMemoryProfileStore
from pagehand.application.checkpoint import CheckpointService
from pagehand.application.keys import KeyService
from pagehand.application.session import SessionRegistry
from pagehand.application.state import StateService
from pagehand.domain.checkpoint import CheckpointPolicy
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.state import Carrier, Cookie, StorageState
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.state import FakeStateCapture, FakeStateVault


def _stack() -> tuple[CheckpointService, FakeClock, FakeStateVault, SessionRegistry, object]:
    clock = FakeClock()
    store = InMemoryProfileStore()
    store.ensure(profile_id="p_1", name="work", now_ms=1)
    keys = KeyService(FakeKeyBackend(), store)
    vault = FakeStateVault()
    state = StateService(
        FakeStateCapture(
            StorageState(
                cookies=(Cookie(name="sid", value="v", domain="a.test", path="/"),),
            )
        ),
        vault,
        AesGcmCipher(),
        keys,
        clock,
    )
    registry = SessionRegistry(
        FakeBrowserDriver(FakePage(url="https://a.test/")), clock, SeqIdGenerator()
    )
    return CheckpointService(state, clock, policy=CheckpointPolicy()), clock, vault, registry, state


def test_t393_stale_checkpoint_is_rejected() -> None:
    from pagehand.domain.checkpoint import accept_checkpoint

    with pytest.raises(PageHandError) as exc:
        accept_checkpoint(seq=1, last_seq=2)
    assert exc.value.code is ErrorCode.STALE_CHECKPOINT
    # AC-026: live wins; deletions propagate; stale checkpoint rejected.
    assert "stale" in exc.value.message.lower()
    assert exc.value.details == {"seq": 1, "last_seq": 2}


async def test_t394_checkpoint_failure_is_honest() -> None:
    checkpoints, clock, vault, registry, _state = _stack()
    session = await registry.open(profile_id="p_1")
    vault.fail_on_save = PageHandError(ErrorCode.STATE_WRITE_FAILED, "disk full")
    with pytest.raises(PageHandError) as exc:
        await checkpoints.force(session, now_ms=clock.now_ms())
    assert exc.value.code in {
        ErrorCode.CHECKPOINT_FAILED,
        ErrorCode.STATE_WRITE_FAILED,
        ErrorCode.STORAGE_TOO_LARGE,
    }
    assert session.checkpoint_seq == 0
    assert Carrier.UNSUPPORTED.value == "unsupported"
