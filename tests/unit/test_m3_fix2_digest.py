"""M3-FIX2 — dispatch digests are keyed and never a brute-force oracle."""

from __future__ import annotations

import hashlib

import pytest

from pagehand.application.dispatch import (
    DispatchLedger,
    digest_comparable,
    digest_payload,
)
from pagehand.domain.dispatch import (
    DIGEST_KEY_ID_LEN,
    is_keyed_digest,
    keyed_digest,
    same_digest_key,
)
from pagehand.domain.errors import ErrorCode, PageHandError
from tests.fakes.clock import FakeClock, SeqIdGenerator


def _ledger() -> DispatchLedger:
    return DispatchLedger(FakeClock(), SeqIdGenerator())


def test_persisted_digest_cannot_recover_a_six_digit_otp() -> None:
    otp = "123456"
    digest = digest_payload({"value": otp})

    assert is_keyed_digest(digest)
    assert len(digest) == 64
    assert digest != hashlib.sha256(otp.encode()).hexdigest()
    for candidate in range(1_000_000):
        value = f"{candidate:06d}"
        assert hashlib.sha256(value.encode()).hexdigest() != digest
    assert digest_comparable(digest) is True
    assert same_digest_key(digest, key_id=digest[:DIGEST_KEY_ID_LEN]) is True
    assert same_digest_key(digest, key_id="0" * DIGEST_KEY_ID_LEN) is False


def test_keyed_digest_changes_with_the_process_key() -> None:
    payload = {"value": "123456"}
    first = keyed_digest(payload, key=b"a" * 32, key_id="0" * 16)
    second = keyed_digest(payload, key=b"b" * 32, key_id="1" * 16)
    assert first != second
    assert is_keyed_digest(first) is True
    assert is_keyed_digest("d1") is False
    assert digest_comparable("d1") is True
    with pytest.raises(ValueError):
        keyed_digest(payload, key=b"", key_id="0" * 16)
    with pytest.raises(ValueError):
        keyed_digest(payload, key=b"a" * 32, key_id="short")


def test_secret_fill_digest_is_value_independent_under_one_opaque_handle() -> None:
    def opaque(handle: str) -> str:
        return digest_payload({"opaque": handle})

    assert opaque("sec_1") == opaque("sec_1")
    assert digest_payload({"value": "123456"}) != digest_payload({"value": "654321"})


def test_same_process_replay_conflicts_and_cross_process_replay_does_not() -> None:
    ledger = _ledger()
    digest = digest_payload({"value": "123456"})
    ledger.claim("otp-key", digest, session_id="s1")
    ledger.commit("otp-key", "ok")

    replay = ledger.claim("otp-key", digest_payload({"value": "123456"}), session_id="s1")
    assert replay.outcome.value == "existing"

    with pytest.raises(PageHandError) as conflict:
        ledger.claim("otp-key", digest_payload({"value": "654321"}), session_id="s1")
    assert conflict.value.code is ErrorCode.IDEMPOTENCY_CONFLICT

    foreign = keyed_digest({"value": "123456"}, key=b"f" * 32, key_id="f" * 16)
    ledger.claim("foreign-key", foreign, session_id="s1")
    ledger.commit("foreign-key", "ok")
    cross_process = ledger.claim(
        "foreign-key", digest_payload({"value": "123456"}), session_id="s1"
    )
    assert cross_process.outcome.value == "existing"
