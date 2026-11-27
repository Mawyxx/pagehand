"""In-memory ProfileStore — deterministic default until durable profiles are enabled."""

from __future__ import annotations

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.profile import Lifecycle, Profile
from pagehand.ports.profiles import WrappedKey


class InMemoryProfileStore:
    def __init__(self) -> None:
        self._by_id: dict[str, Profile] = {}
        self._by_name: dict[str, str] = {}
        self._keys: dict[str, WrappedKey] = {}

    def ensure(self, *, profile_id: str, name: str, now_ms: int) -> Profile:
        existing = self.by_name(name)
        if existing is not None:
            return existing
        profile = Profile(
            profile_id=profile_id,
            name=name,
            lifecycle=Lifecycle.CREATED,
            created_ms=now_ms,
            updated_ms=now_ms,
        )
        self._by_id[profile_id] = profile
        self._by_name[name] = profile_id
        return profile

    def get(self, profile_id: str) -> Profile:
        profile = self._by_id.get(profile_id)
        if profile is None:
            raise PageHandError(
                ErrorCode.PROFILE_NOT_FOUND,
                "profile not found",
                details={"profile_id": profile_id},
            )
        return profile

    def by_name(self, name: str) -> Profile | None:
        profile_id = self._by_name.get(name)
        return None if profile_id is None else self._by_id[profile_id]

    def list(self) -> list[Profile]:
        return [
            profile
            for profile in sorted(self._by_id.values(), key=lambda item: item.name)
            if profile.lifecycle is not Lifecycle.DELETED
        ]

    def save(self, profile: Profile) -> Profile:
        current = self.get(profile.profile_id)
        if current.name != profile.name:
            raise PageHandError(
                ErrorCode.PROFILE_CONFLICT,
                "profile name cannot be renamed in place",
                details={"profile_id": profile.profile_id},
            )
        self._by_id[profile.profile_id] = profile
        return profile

    def save_key(
        self,
        *,
        profile_id: str,
        key_id: str,
        wrapped: bytes,
        alg: str,
        now_ms: int,
    ) -> WrappedKey:
        self.get(profile_id)
        existing = self._keys.get(profile_id)
        created = now_ms if existing is None else existing.created_ms
        record = WrappedKey(
            profile_id=profile_id,
            key_id=key_id,
            wrapped=wrapped,
            alg=alg,
            created_ms=created,
            rotated_ms=now_ms,
        )
        self._keys[profile_id] = record
        return record

    def load_key(self, profile_id: str) -> WrappedKey | None:
        return self._keys.get(profile_id)

    def purge(self, profile_id: str) -> bool:
        """Hard delete: profile row, wrapped key and name binding."""
        profile = self._by_id.pop(profile_id, None)
        self._keys.pop(profile_id, None)
        if profile is not None:
            self._by_name.pop(profile.name, None)
        return profile is not None

    def purge_data(self, profile_id: str) -> None:
        """Delete credential material but keep the lifecycle tombstone."""
        self._keys.pop(profile_id, None)

    def close(self) -> None:
        return None

    def stats(self) -> dict[str, int]:
        """Test/diagnostic view; not part of the port."""
        return {"profiles": len(self._by_id), "keys": len(self._keys)}
