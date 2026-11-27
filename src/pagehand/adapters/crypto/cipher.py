"""AES-256-GCM cipher adapter — a thin port wrapper over the AEAD owner."""

from __future__ import annotations

from pagehand.adapters.crypto.aead import open_, seal


class AesGcmCipher:
    def seal(self, key: bytes, plaintext: bytes, *, aad: bytes) -> tuple[bytes, bytes]:
        return seal(key, plaintext, aad=aad)

    def open(self, key: bytes, nonce: bytes, ciphertext: bytes, *, aad: bytes) -> bytes:
        return open_(key, nonce, ciphertext, aad=aad)
