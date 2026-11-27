"""Profile lifecycle service — idempotent ensure, derived status, audited delete."""

from __future__ import annotations

import threading

from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.application.keys import KeyService
from pagehand.application.profile_admin import (
    DEFAULT_LIST_LIMIT,
    MAX_LIST_LIMIT,
    ProfileAdminMixin,
)
from pagehand.application.profile_rotation import AuthRotationMixin
from pagehand.application.profile_seed import seed_state
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.state import StateService
from pagehand.domain.auth_epoch import AuthEpochGuard
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.profile import Lifecycle, Profile, validate_name
from pagehand.ports.clock import Clock
from pagehand.ports.home import ProfileHome
from pagehand.ports.ids import IdGenerator
from pagehand.ports.profiles import ProfileStore


class ProfilesService(ProfileAdminMixin, AuthRotationMixin):
    def __init__(
        self,
        store: ProfileStore,
        sessions: SessionRegistry,
        clock: Clock,
        ids: IdGenerator,
        *,
        audit: AuditLog,
        keys: KeyService | None = None,
        state: StateService | None = None,
        home: ProfileHome | None = None,
        context_mode: str = "ephemeral",
        max_lifetime_ms: int = 0,
        list_default: int = DEFAULT_LIST_LIMIT,
        list_max: int = MAX_LIST_LIMIT,
        auth_guard: AuthEpochGuard | None = None,
    ) -> None:
        self._store = store
        self._sessions = sessions
        self._clock = clock
        self._ids = ids
        self._audit = audit
        self._keys = keys
        self._state = state
        self._home = home
        self._context_mode = context_mode
        self._max_lifetime_ms = max_lifetime_ms
        self._list_default = list_default
        self._list_max = list_max
        self._rotate_lock = threading.Lock()
        self._auth_guard = auth_guard or AuthEpochGuard()

    def ensure(self, name: str) -> Profile:
        validate_name(name)
        existing = self._store.by_name(name)
        if existing is not None:
            if existing.lifecycle is Lifecycle.ARCHIVED:
                raise PageHandError(
                    ErrorCode.PROFILE_ARCHIVED,
                    "profile name belongs to an archived profile",
                    details={"profile_id": existing.profile_id, "name": name},
                )
            if existing.lifecycle is Lifecycle.DELETED:
                raise PageHandError(
                    ErrorCode.PROFILE_CONFLICT,
                    "profile name belongs to a deleted profile",
                    details={"profile_id": existing.profile_id, "name": name},
                )
            return existing
        profile = self._store.ensure(
            profile_id=self._ids.profile(),
            name=name,
            now_ms=self._clock.now_ms(),
        )
        self._ensure_key(profile.profile_id)
        return profile

    def ensure_id(self, profile_id: str, name: str) -> Profile:
        if not profile_id:
            raise PageHandError(ErrorCode.TOOL_ACTION_INVALID, "profile_id is required")
        by_name = self._store.by_name(name)
        if by_name is not None and by_name.profile_id != profile_id:
            raise PageHandError(
                ErrorCode.PROFILE_CONFLICT,
                "profile name is bound to a different id",
                details={"profile_id": profile_id, "owner_id": by_name.profile_id, "name": name},
            )
        try:
            return self._store.get(profile_id)
        except PageHandError as exc:
            if exc.code is not ErrorCode.PROFILE_NOT_FOUND:
                raise
        profile = self._store.ensure(profile_id=profile_id, name=name, now_ms=self._clock.now_ms())
        self._ensure_key(profile.profile_id)
        return profile

    def get(self, profile_id: str) -> Profile:
        return self._store.get(profile_id)

    def auth_epoch(self, profile_id: str) -> int:
        return self._store.get(profile_id).auth_epoch

    def assert_auth_blob(self, profile_id: str, blob_epoch: int) -> None:
        """One owner for the stale/reuse decision (clone/import/restore)."""
        self._auth_guard.assert_blob(
            profile_id,
            current_epoch=self.auth_epoch(profile_id),
            blob_epoch=blob_epoch,
        )

    def list(self) -> list[dict[str, object]]:
        return [self.describe(profile) for profile in self._store.list()]

    def describe(self, profile: Profile) -> dict[str, object]:
        """One derived-status view for list and both MCP profile routes."""
        return self._info(profile)

    async def open(
        self,
        *,
        profile_name: str | None = None,
        profile_id: str | None = None,
        owner_id: str = "agent",
        attach: bool = False,
    ) -> Session:
        profile = self._resolve(profile_name=profile_name, profile_id=profile_id)
        profile.ensure_openable()
        home_dir = self._prepare_home(profile.profile_id)
        session = await self._sessions.open(
            profile_id=profile.profile_id,
            profile_name=profile.name,
            owner_id=owner_id,
            attach=attach,
            context_mode=self._context_mode,
            max_lifetime_ms=self._max_lifetime_ms,
            home_dir=home_dir,
        )
        session.auth_epoch = profile.auth_epoch
        await seed_state(self._state, session, profile, now_ms=self._clock.now_ms())
        return session

    async def archive(self, profile_id: str) -> Profile:
        profile = self._store.get(profile_id)
        profile.ensure_openable()
        live = self._sessions.live_for(profile_id)
        if live is not None:
            raise PageHandError(
                ErrorCode.PROFILE_BUSY,
                "profile has a live session and cannot be archived",
                details={
                    "profile_id": profile_id,
                    "session_id": live.session_id,
                    "attachable": True,
                },
            )
        return self._store.save(profile.archive(self._clock.now_ms()))

    async def delete(self, profile_id: str, *, force: bool = False) -> Profile:
        profile = self._store.get(profile_id)
        if profile.lifecycle is Lifecycle.DELETED:
            raise PageHandError(
                ErrorCode.PROFILE_NOT_FOUND,
                "profile was deleted",
                details={"profile_id": profile_id},
            )
        live = self._sessions.live_for(profile_id)
        if live is not None:
            if not force:
                raise PageHandError(
                    ErrorCode.PROFILE_BUSY,
                    "profile has a live session; force is required",
                    details={
                        "profile_id": profile_id,
                        "session_id": live.session_id,
                        "force_required": True,
                        "attachable": True,
                    },
                )
            self._audit_force_delete(profile, live)
            await self._sessions.close(live.session_id)
        deleted = self._store.save(profile.delete(self._clock.now_ms()))
        self._auth_guard.forget(profile_id)
        if self._state is not None:
            self._state.delete(profile_id)
        self._store.purge_data(profile_id)
        if self._home is not None:
            self._home.remove(profile_id)
        return deleted

    def close(self) -> None:
        self._store.close()

    def purge_tombstone(self, profile_id: str) -> bool:
        """Rollback path: remove a profile row that was created by this attempt."""
        return self._store.purge(profile_id)

    def _resolve(self, *, profile_name: str | None, profile_id: str | None) -> Profile:
        if profile_name is not None and profile_id is not None:
            profile = self.ensure_id(profile_id, profile_name)
            if profile.name != profile_name:
                raise PageHandError(
                    ErrorCode.PROFILE_CONFLICT,
                    "profile id and name disagree",
                    details={"profile_id": profile_id, "name": profile_name},
                )
            return profile
        if profile_name is not None:
            return self.ensure(profile_name)
        if profile_id is not None:
            return self.ensure_id(profile_id, profile_id)
        return self.ensure_id("default", "default")

    def _ensure_key(self, profile_id: str) -> None:
        if self._keys is not None:
            self._keys.ensure_dek(profile_id, now_ms=self._clock.now_ms())

    def _prepare_home(self, profile_id: str) -> str:
        if self._home is None:
            return ""
        if self._context_mode == "persistent":
            return self._home.ensure(profile_id)
        if self._home.exists(profile_id):
            raise PageHandError(
                ErrorCode.CONFIG_INVALID,
                "profile has a persistent context; open it with context_mode=persistent",
                details={
                    "profile_id": profile_id,
                    "existing_mode": "persistent",
                    "requested_mode": "ephemeral",
                },
            )
        return ""

    def _audit_force_delete(self, profile: Profile, live: Session) -> None:
        self._audit.record(
            AuditRecord(
                seq=0,
                tool="page_session",
                action="force_delete",
                session_id=live.session_id,
                element_id=None,
                snapshot_id=None,
                duration_ms=0,
                result=f"profile_deleted:{profile.profile_id}",
            )
        )
