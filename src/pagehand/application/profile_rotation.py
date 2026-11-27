"""Auth rotation — the one owner of epoch bumps and persistent-home revocation.

Why separate: `ProfilesService` stays a thin lifecycle owner and the file-size
cap holds. Rotation has two effects that must stay together: the epoch advances
and every persistent credential (the Playwright `user_data_dir`) is destroyed.
A revocation that leaves the home in place can be resurrected by a restart and
then re-stamped with the new epoch (T-401).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pagehand.application.audit import AuditLog, AuditRecord
from pagehand.domain.auth_epoch import AuthEpochGuard
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.clock import Clock
from pagehand.ports.home import ProfileHome
from pagehand.ports.profiles import ProfileStore

if TYPE_CHECKING:
    from pagehand.application.session import Session, SessionRegistry
    from pagehand.application.state import StateService


class AuthRotationMixin:
    _store: ProfileStore
    _sessions: SessionRegistry
    _state: StateService | None
    _home: ProfileHome | None
    _clock: Clock
    _auth_guard: AuthEpochGuard
    _audit: AuditLog

    def live_session(self, profile_id: str) -> Session | None:
        return self._sessions.live_for(profile_id)

    def rotate_auth(self, profile_id: str) -> dict[str, object]:
        profile = self._store.get(profile_id)
        live = self.live_session(profile_id)
        if live is not None:
            # A live context still holds pre-rotation credentials. Stamping its
            # next checkpoint with the new epoch would make revoked cookies look
            # current after a restart (T-401).
            raise PageHandError(
                ErrorCode.PROFILE_BUSY,
                "profile has a live session; close or hand off it before rotating auth",
                details={
                    "profile_id": profile_id,
                    "session_id": live.session_id,
                    "recoverable": True,
                    "hint": "page_session close|pause, rotate_auth, then re-authenticate",
                },
            )
        had_state = self._state is not None and (
            self._state.load_checkpoint(profile_id, now_ms=self._clock.now_ms()) is not None
        )
        # Destroy persistent credentials BEFORE the epoch moves. If the wipe
        # fails, rotation is aborted so a restart cannot resurrect a cookie and
        # re-stamp it with the new epoch.
        cleared = self._clear_persistent_home(profile_id)
        rotated = self._store.save(profile.rotate_auth(self._clock.now_ms()))
        self._auth_guard.rotated(profile_id)
        if had_state:
            self._auth_guard.untrust(profile_id)
        self._audit.record(
            AuditRecord(
                seq=0,
                tool="page_profile",
                action="rotate_auth",
                session_id=None,
                element_id=None,
                snapshot_id=None,
                duration_ms=0,
                result=f"auth_rotated:{profile_id}:{rotated.auth_epoch}",
            )
        )
        return {
            "profile_id": rotated.profile_id,
            "auth_epoch": rotated.auth_epoch,
            "reauth_required": had_state,
            "persistent_home_cleared": cleared,
        }

    def _clear_persistent_home(self, profile_id: str) -> bool:
        home = self._home
        if home is None or not home.exists(profile_id):
            return False
        try:
            home.remove(profile_id)
        except OSError as exc:
            raise PageHandError(
                ErrorCode.STATE_WRITE_FAILED,
                "persistent profile home could not be cleared; auth rotation aborted",
                details={"profile_id": profile_id, "recoverable": True},
            ) from exc
        return True


__all__ = ["AuthRotationMixin"]
