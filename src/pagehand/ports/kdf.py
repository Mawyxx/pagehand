"""KDF port — passphrase stretching and per-bundle salt generation."""

from __future__ import annotations

from typing import Protocol


class PassphraseKdf(Protocol):
    def derive(self, secret: bytes, salt: bytes) -> bytes: ...

    def new_salt(self) -> bytes: ...
