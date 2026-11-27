"""State ports — capture/restore at the browser edge and the ciphertext vault."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pagehand.domain.state import Carrier, StorageState
from pagehand.ports.browser import PageHandle


@dataclass(frozen=True, slots=True)
class StateRecord:
    """One ciphertext row; there is no plaintext column to forget to encrypt."""

    profile_id: str
    version: int
    nonce: bytes
    ciphertext: bytes
    aad: str
    updated_ms: int


class StateCapture(Protocol):
    async def capture(self, page: PageHandle, *, carrier: Carrier) -> StorageState: ...

    async def restore(
        self, page: PageHandle, state: StorageState, *, navigate: bool = True
    ) -> None: ...


class StateVault(Protocol):
    def load(self, profile_id: str) -> StateRecord | None: ...

    def save(
        self,
        *,
        profile_id: str,
        version: int,
        nonce: bytes,
        ciphertext: bytes,
        aad: str,
        now_ms: int,
    ) -> StateRecord: ...

    def delete(self, profile_id: str) -> None: ...

    def close(self) -> None: ...
