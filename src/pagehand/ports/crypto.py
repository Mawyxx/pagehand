"""Cipher port — the application seals state without importing crypto adapters."""

from __future__ import annotations

from typing import Protocol


class Cipher(Protocol):
    def seal(self, key: bytes, plaintext: bytes, *, aad: bytes) -> tuple[bytes, bytes]: ...

    def open(self, key: bytes, nonce: bytes, ciphertext: bytes, *, aad: bytes) -> bytes: ...
