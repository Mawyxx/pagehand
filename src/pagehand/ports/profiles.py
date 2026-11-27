"""ProfileStore port — durable profile lifecycle + wrapped profile key rows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pagehand.domain.profile import Profile


@dataclass(frozen=True, slots=True)
class WrappedKey:
    profile_id: str
    key_id: str
    wrapped: bytes
    alg: str
    created_ms: int
    rotated_ms: int


class ProfileStore(Protocol):
    def ensure(self, *, profile_id: str, name: str, now_ms: int) -> Profile: ...

    def get(self, profile_id: str) -> Profile: ...

    def by_name(self, name: str) -> Profile | None: ...

    def list(self) -> list[Profile]: ...

    def save(self, profile: Profile) -> Profile: ...

    def save_key(
        self,
        *,
        profile_id: str,
        key_id: str,
        wrapped: bytes,
        alg: str,
        now_ms: int,
    ) -> WrappedKey: ...

    def load_key(self, profile_id: str) -> WrappedKey | None: ...

    def purge(self, profile_id: str) -> bool: ...

    def purge_data(self, profile_id: str) -> None: ...

    def close(self) -> None: ...
