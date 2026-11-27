"""Deterministic KeyBackend fake — real AEAD, predictable key ids/DEKs."""

from __future__ import annotations

from pagehand.adapters.crypto.aead import open_, seal

_MASTER = bytes(range(32))


class FakeKeyBackend:
    name = "fake"

    def __init__(self) -> None:
        self._wraps = 0
        self._deks = 0

    @property
    def key_id(self) -> str:
        return f"fake:{self._wraps}"

    def new_dek(self) -> bytes:
        self._deks += 1
        return bytes([self._deks]) * 32

    def wrap(self, dek: bytes, *, aad: bytes) -> tuple[str, bytes]:
        self._wraps += 1
        nonce = self._wraps.to_bytes(12, "big")
        _, ciphertext = seal(_MASTER, dek, aad=aad, nonce=nonce)
        return f"k{self._wraps}_{nonce.hex()}", nonce + ciphertext

    def unwrap(self, wrapped: bytes, *, aad: bytes, key_id: str) -> bytes:
        return open_(_MASTER, wrapped[:12], wrapped[12:], aad=aad)

    def available(self) -> bool:
        return True

    def reason(self) -> str:
        return "fake backend"
