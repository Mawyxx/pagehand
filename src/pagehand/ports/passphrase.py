"""Passphrase port — resolves an operator-held passphrase reference.

Why a port: bundle KDF input must never be read from a tool argument (it would
land in the transcript) and must not be read directly by application code.
"""

from __future__ import annotations

from typing import Protocol


class PassphraseSource(Protocol):
    def resolve(self, ref: str | None) -> bytes: ...
