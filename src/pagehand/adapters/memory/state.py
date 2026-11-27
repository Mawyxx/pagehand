"""In-memory StateVault — process-only fallback when durable profiles are off."""

from __future__ import annotations

from pagehand.ports.state import StateRecord


class InMemoryStateVault:
    def __init__(self) -> None:
        self._rows: dict[str, StateRecord] = {}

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
        self._rows.pop(profile_id, None)

    def close(self) -> None:
        return None

    def stats(self) -> dict[str, int]:
        """Test/diagnostic view; not part of the port."""
        return {"states": len(self._rows)}
