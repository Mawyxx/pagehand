"""T-041 — idempotency: keyed hash over key+payload, status only, never values."""

from __future__ import annotations

from pagehand.application.idempotency import IdempotencyStore

SECRET = b"test-secret"


def test_same_key_and_payload_replays_status() -> None:
    store = IdempotencyStore(SECRET)
    store.put("reg-1", {"element_id": "el_1", "values": {"email": "a@b.c"}}, {"status": "ok"})
    assert store.get("reg-1", {"element_id": "el_1", "values": {"email": "a@b.c"}}) == {
        "status": "ok"
    }


def test_different_payload_misses() -> None:
    store = IdempotencyStore(SECRET)
    store.put("reg-1", {"values": {"email": "a@b.c"}}, {"status": "ok"})
    assert store.get("reg-1", {"values": {"email": "x@y.z"}}) is None


def test_different_key_misses() -> None:
    store = IdempotencyStore(SECRET)
    store.put("reg-1", {"values": {"email": "a@b.c"}}, {"status": "ok"})
    assert store.get("reg-2", {"values": {"email": "a@b.c"}}) is None


def test_key_is_secret_bound() -> None:
    store = IdempotencyStore(SECRET)
    store.put("reg-1", {"values": {}}, {"status": "ok"})
    other = IdempotencyStore(b"other-secret")
    assert other.get("reg-1", {"values": {}}) is None


def test_ledger_never_stores_values() -> None:
    store = IdempotencyStore(SECRET)
    payload = {"element_id": "el_1", "values": {"password": "GoodPass123"}}
    store.put("reg-1", payload, {"status": "ok", "snapshot_id": "snap_1"})
    ledger = repr(store._seen)  # noqa: SLF001
    assert "GoodPass123" not in ledger
    assert "password" not in ledger
    assert "snap_1" in ledger


def test_key_is_a_hash_not_the_raw_key() -> None:
    store = IdempotencyStore(SECRET)
    store.put("reg-1", {"values": {}}, {"status": "ok"})
    keys = list(store._seen)  # noqa: SLF001
    assert keys and all(len(key) == 64 for key in keys)
    assert "reg-1" not in keys
