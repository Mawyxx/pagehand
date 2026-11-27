"""Profile key service — per-profile DEK wrapped by one key backend.

One owner for the ensure/unwrap/rotate policy. The wrapped DEK lives in the
profile store; plaintext DEKs never leave memory and are never persisted.
"""

from __future__ import annotations

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.keys import dek_aad
from pagehand.ports.keys import KeyBackend
from pagehand.ports.profiles import ProfileStore, WrappedKey

ALG = "AES-256-GCM"


class KeyService:
    def __init__(self, backend: KeyBackend, store: ProfileStore) -> None:
        self._backend = backend
        self._store = store

    @property
    def backend_name(self) -> str:
        return self._backend.name

    def ensure_dek(self, profile_id: str, *, now_ms: int) -> WrappedKey:
        existing = self._store.load_key(profile_id)
        if existing is not None:
            return existing
        dek = self._backend.new_dek()
        self._check_dek(dek)
        key_id, wrapped = self._backend.wrap(dek, aad=dek_aad(profile_id))
        return self._store.save_key(
            profile_id=profile_id,
            key_id=key_id,
            wrapped=wrapped,
            alg=ALG,
            now_ms=now_ms,
        )

    def unwrap_dek(self, profile_id: str, *, now_ms: int) -> bytes:
        record = self.ensure_dek(profile_id, now_ms=now_ms)
        return self._backend.unwrap(
            record.wrapped,
            aad=dek_aad(profile_id),
            key_id=record.key_id,
        )

    def rotate(self, profile_id: str, *, now_ms: int) -> WrappedKey:
        """Rewrap the same DEK: no profile payload is re-encrypted (AAD excludes key_id)."""
        dek = self.unwrap_dek(profile_id, now_ms=now_ms)
        key_id, wrapped = self._backend.wrap(dek, aad=dek_aad(profile_id))
        return self._store.save_key(
            profile_id=profile_id,
            key_id=key_id,
            wrapped=wrapped,
            alg=ALG,
            now_ms=now_ms,
        )

    def backend_reason(self) -> str:
        return self._backend.reason()

    @staticmethod
    def _check_dek(dek: bytes) -> None:
        if len(dek) != 32:
            raise PageHandError(
                ErrorCode.KEY_MISMATCH,
                "a profile DEK must be 32 bytes",
                details={"bytes": len(dek)},
            )
