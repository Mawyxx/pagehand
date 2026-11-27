"""State fakes — capture double and in-memory vault for unit tests."""

from __future__ import annotations

from pagehand.domain.errors import PageHandError
from pagehand.domain.state import Carrier, StorageState
from pagehand.ports.state import StateRecord


class FakeStateCapture:
    def __init__(self, state: StorageState | None = None) -> None:
        self.state = state or StorageState()
        self.captures = 0
        self.carriers: list[Carrier] = []
        self.restored: list[StorageState] = []

    async def capture(self, page: object, *, carrier: Carrier) -> StorageState:
        self.captures += 1
        self.carriers.append(carrier)
        return self.state

    async def restore(self, page: object, state: StorageState, *, navigate: bool = True) -> None:
        self.restored.append(state)
        self.state = state


class FakeStateVault:
    def __init__(self) -> None:
        self._rows: dict[str, StateRecord] = {}
        self.fail_on_save: PageHandError | None = None
        self.saves = 0
        self.deletes = 0

    def load(self, profile_id: str) -> StateRecord | None:
        return self._rows.get(profile_id)

    def save(
        self,
        *,
        profile_id: str,
        version: int,
        nonce: bytes,
        ciphertext: bytes,
        aad: str,
        now_ms: int,
    ) -> StateRecord:
        if self.fail_on_save is not None:
            raise self.fail_on_save
        self.saves += 1
        record = StateRecord(
            profile_id=profile_id,
            version=version,
            nonce=nonce,
            ciphertext=ciphertext,
            aad=aad,
            updated_ms=now_ms,
        )
        self._rows[profile_id] = record
        return record

    def delete(self, profile_id: str) -> None:
        self.deletes += 1
        self._rows.pop(profile_id, None)

    def close(self) -> None:
        return None
