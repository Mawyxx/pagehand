"""Scrypt passphrase KDF adapter — standard parameters, CSPRNG salt."""

from __future__ import annotations

from os import urandom

from pagehand.adapters.crypto.aead import derive_passphrase
from pagehand.domain.bundle import SALT_BYTES


class ScryptPassphraseKdf:
    def derive(self, secret: bytes, salt: bytes) -> bytes:
        return derive_passphrase(secret, salt)

    def new_salt(self) -> bytes:
        return urandom(SALT_BYTES)
