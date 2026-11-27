"""Unit — key rotation: same DEK, old wrapping key fails, new key opens."""

from __future__ import annotations

from pathlib import Path

import pytest

from pagehand.adapters.crypto.aead import open_, seal
from pagehand.adapters.sqlite.profiles import SqliteProfileStore
from pagehand.application.keys import KeyService
from pagehand.domain.errors import ErrorCode, PageHandError


class RotatingKeyBackend:
    name = "rotating"

    def __init__(self) -> None:
        self.version = 1
        self.masters = {1: bytes(range(32))}
        self._deks = 0

    @property
    def key_id(self) -> str:
        return f"k{self.version}"

    def new_dek(self) -> bytes:
        self._deks += 1
        return bytes([self._deks]) * 32

    def wrap(self, dek: bytes, *, aad: bytes) -> tuple[str, bytes]:
        nonce, ciphertext = seal(self.masters[self.version], dek, aad=aad)
        return f"k{self.version}:{nonce.hex()}", nonce + ciphertext

    def unwrap(self, wrapped: bytes, *, aad: bytes, key_id: str) -> bytes:
        if not key_id.startswith(f"k{self.version}:"):
            raise PageHandError(ErrorCode.KEY_MISMATCH, "old wrapping key is gone")
        return open_(self.masters[self.version], wrapped[:12], wrapped[12:], aad=aad)

    def available(self) -> bool:
        return True

    def reason(self) -> str:
        return "rotating test backend"

    def rotate_master(self) -> None:
        self.version += 1
        self.masters[self.version] = bytes(range(self.version, self.version + 32))


def _error(exc: pytest.ExceptionInfo[PageHandError]) -> ErrorCode:
    return exc.value.code


def test_rotation_rewraps_the_same_dek_and_old_key_fails(tmp_path: Path) -> None:
    store = SqliteProfileStore(tmp_path / "pagehand.db", now_ms=1)
    store.ensure(profile_id="p_1", name="work", now_ms=1)
    backend = RotatingKeyBackend()
    keys = KeyService(backend, store)
    first = keys.ensure_dek("p_1", now_ms=1)
    dek = keys.unwrap_dek("p_1", now_ms=1)
    rotated = keys.rotate("p_1", now_ms=2)
    assert rotated.key_id != first.key_id
    assert keys.unwrap_dek("p_1", now_ms=2) == dek
    backend.rotate_master()
    with pytest.raises(PageHandError) as exc:
        backend.unwrap(first.wrapped, aad=b"x", key_id=first.key_id)
    assert _error(exc) == ErrorCode.KEY_MISMATCH
    new_key_id, new_wrapped = backend.wrap(dek, aad=b"x")
    assert backend.unwrap(new_wrapped, aad=b"x", key_id=new_key_id) == dek
    raw = store.connection.execute(
        "SELECT wrapped_dek FROM profile_keys WHERE profile_id='p_1'"
    ).fetchone()
    assert raw is not None
    assert dek not in bytes(raw[0])
    store.close()
