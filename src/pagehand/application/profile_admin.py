"""Profile administration — paginated listing, key rotation and clone.

Why a mixin: `ProfilesService` stays a thin lifecycle owner; clone/rotation are a
cohesive administrative concern that must still call the same store, key and state
owners instead of cloning their rules.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.application.keys import KeyService
from pagehand.application.session import Session, SessionRegistry
from pagehand.application.state import LoadedCheckpoint
from pagehand.domain.auth_epoch import AuthEpochGuard
from pagehand.domain.checkpoint import Checkpoint, SessionPhase
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.profile import Lifecycle, Profile, ProfileStatus, validate_name
from pagehand.domain.state import StorageState
from pagehand.ports.clock import Clock
from pagehand.ports.home import ProfileHome
from pagehand.ports.ids import IdGenerator
from pagehand.ports.profiles import ProfileStore

if TYPE_CHECKING:
    from pagehand.application.state import StateService

DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 200


class ProfileAdminMixin:
    _store: ProfileStore
    _sessions: SessionRegistry
    _clock: Clock
    _ids: IdGenerator
    _audit: AuditLog
    _keys: KeyService | None
    _home: ProfileHome | None
    _context_mode: str
    _state: StateService | None
    _rotate_lock: Any
    _list_default: int
    _list_max: int
    _auth_guard: AuthEpochGuard
    list: Callable[[], list[dict[str, object]]]
    _ensure_key: Callable[[str], None]

    def _info(self, profile: Profile) -> dict[str, object]:
        live = self._sessions.live_for(profile.profile_id)
        suspended = live is not None and live.phase() in {
            SessionPhase.SUSPENDED,
            SessionPhase.EXPIRED,
            SessionPhase.PAUSED,
        }
        status = ProfileStatus.SUSPENDED if suspended else profile.status(live=live is not None)
        return {
            "profile_id": profile.profile_id,
            "name": profile.name,
            "lifecycle": profile.lifecycle.value,
            "status": status.value,
            "session_state": None if live is None else live.state,
            "live_session_id": None if live is None else live.session_id,
            "created_ms": profile.created_ms,
            "updated_ms": profile.updated_ms,
            "auth_epoch": profile.auth_epoch,
        }

    def list_page(
        self, *, limit: int | None = None, offset: int | None = None
    ) -> dict[str, object]:
        chosen = self._list_default if limit is None else limit
        start = 0 if offset is None else offset
        if (
            isinstance(chosen, bool)
            or not isinstance(chosen, int)
            or not 1 <= chosen <= self._list_max
        ):
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "list limit is out of range",
                details={"param": "limit", "min": 1, "max": self._list_max},
            )
        if isinstance(start, bool) or not isinstance(start, int) or start < 0:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "list offset is out of range",
                details={"param": "offset", "min": 0},
            )
        rows = self.list()
        page = rows[start : start + chosen]
        return {
            "profiles": page,
            "total": len(rows),
            "limit": chosen,
            "offset": start,
            "has_more": start + chosen < len(rows),
        }

    def resolve_existing(
        self, *, profile_name: str | None = None, profile_id: str | None = None
    ) -> Profile:
        profile = self._resolve_existing(profile_name=profile_name, profile_id=profile_id)
        if profile.lifecycle is not Lifecycle.CREATED:
            raise PageHandError(
                ErrorCode.PROFILE_ARCHIVED,
                "profile lifecycle does not allow this read",
                details={
                    "profile_id": profile.profile_id,
                    "lifecycle": profile.lifecycle.value,
                },
            )
        return profile

    def _resolve_existing(
        self, *, profile_name: str | None = None, profile_id: str | None = None
    ) -> Profile:
        if profile_name is not None and profile_id is not None:
            by_name = self._store.by_name(profile_name)
            profile = self._store.get(profile_id)
            if by_name is None or by_name.profile_id != profile.profile_id:
                raise PageHandError(
                    ErrorCode.PROFILE_CONFLICT,
                    "profile id and name disagree",
                    details={"profile_id": profile_id, "name": profile_name},
                )
            return profile
        if profile_name is not None:
            by_name_profile = self._store.by_name(profile_name)
            if by_name_profile is None:
                raise PageHandError(
                    ErrorCode.PROFILE_NOT_FOUND,
                    "profile not found",
                    details={"name": profile_name},
                )
            return by_name_profile
        if profile_id is not None:
            return self._store.get(profile_id)
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "profile_id or profile_name is required",
            details={"param": "profile_id"},
        )

    def require_persisted_view(self, profile_id: str) -> None:
        live = self._sessions.live_for(profile_id)
        if live is not None and live.checkpoint_seq == 0:
            raise PageHandError(
                ErrorCode.PROFILE_BUSY,
                "live session must be checkpointed before persisted state is exported",
                details={
                    "profile_id": profile_id,
                    "session_id": live.session_id,
                    "reason": "checkpoint_required",
                },
            )

    def rotate_key(self, profile_id: str) -> dict[str, object]:
        profile = self._store.get(profile_id)
        profile.ensure_openable()
        keys = self._keys
        if keys is None:
            raise PageHandError(
                ErrorCode.KEY_BACKEND_UNAVAILABLE,
                "no key backend is configured",
                details={"profile_id": profile_id},
            )
        with self._rotate_lock:
            record = keys.rotate(profile_id, now_ms=self._clock.now_ms())
        self._audit.record(
            AuditRecord(
                seq=0,
                tool="page_profile",
                action="rotate_key",
                session_id=None,
                element_id=None,
                snapshot_id=None,
                duration_ms=0,
                result=f"key_rotated:{profile_id}:{record.key_id}",
            )
        )
        return {
            "profile_id": profile_id,
            "key_id": record.key_id,
            "alg": record.alg,
            "rotated_ms": record.rotated_ms,
        }

    def clone(self, source_id: str, name: str) -> Profile:
        validate_name(name)
        live, loaded = self._clone_source(source_id, name)
        target = self._store.ensure(
            profile_id=self._ids.profile(), name=name, now_ms=self._clock.now_ms()
        )
        self._ensure_key(target.profile_id)
        try:
            if loaded is not None and self._state is not None:
                self._clone_state(source_id, target, loaded.state, loaded.checkpoint, self._state)
        except BaseException:
            self._discard_clone(target)
            raise
        self._audit.record(
            AuditRecord(
                seq=0,
                tool="page_profile",
                action="clone",
                session_id=None,
                element_id=None,
                snapshot_id=None,
                duration_ms=0,
                result=f"cloned:{source_id}->{target.profile_id}",
            )
        )
        return target

    def _clone_source(
        self, source_id: str, name: str
    ) -> tuple[Session | None, LoadedCheckpoint | None]:
        source = self._store.get(source_id)
        source.ensure_openable()
        if self._store.by_name(name) is not None:
            raise PageHandError(
                ErrorCode.PROFILE_CONFLICT,
                "clone target name already exists",
                details={"name": name},
            )
        live = self._sessions.live_for(source_id)
        if live is not None and live.checkpoint_seq == 0:
            raise PageHandError(
                ErrorCode.PROFILE_BUSY,
                "live profile must be checkpointed before it can be cloned",
                details={
                    "profile_id": source_id,
                    "session_id": live.session_id,
                    "reason": "checkpoint_required",
                },
            )
        loaded = (
            None
            if self._state is None
            else self._state.load_checkpoint(source_id, now_ms=self._clock.now_ms())
        )
        blob_epoch = source.auth_epoch if loaded is None else loaded.checkpoint.auth_epoch
        self._auth_guard.assert_cloneable(source, blob_epoch=blob_epoch)
        if loaded is not None and (loaded.state.idb.persisted() or loaded.state.caches.persisted()):
            self._check_carrier_copy(source_id, live is not None)
        return live, loaded

    def _check_carrier_copy(self, source_id: str, live: bool) -> None:
        if self._context_mode != "persistent" or self._home is None:
            raise PageHandError(
                ErrorCode.IDB_EXPORT_UNSUPPORTED,
                "persistent IndexedDB/cache state cannot be cloned into an ephemeral profile",
                details={"profile_id": source_id, "carrier": "persistent"},
            )
        if live or not self._home.exists(source_id):
            raise PageHandError(
                ErrorCode.IDB_EXPORT_UNSUPPORTED,
                "persistent context directory can only be copied while closed",
                details={"profile_id": source_id, "carrier": "persistent"},
            )

    def _clone_state(
        self,
        source_id: str,
        target: Profile,
        state: StorageState,
        checkpoint: Checkpoint,
        state_service: StateService,
    ) -> None:
        if self._home is not None and (state.idb.persisted() or state.caches.persisted()):
            self._home.copy(source_id, target.profile_id)
        now = self._clock.now_ms()
        state_service.persist(
            target.profile_id,
            state,
            Checkpoint(
                seq=1,
                at_ms=now,
                last_url=checkpoint.last_url,
                tabs=checkpoint.tabs,
                consistent=True,
            ),
            now_ms=now,
        )

    def _discard_clone(self, target: Profile) -> None:
        try:
            self._store.purge(target.profile_id)
        except PageHandError:
            return
        if self._home is not None and self._home.exists(target.profile_id):
            self._home.remove(target.profile_id)
