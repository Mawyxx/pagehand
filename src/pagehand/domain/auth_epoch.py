"""Auth epoch policy — a pre-rotation snapshot is stale, a reused one conflicts.

Why: OAuth providers with rotating refresh tokens revoke the whole family when
an old token is replayed. A checkpoint carries the epoch it was written under;
restoring or cloning it after a rotation must never silently reuse credentials.
"""

from __future__ import annotations

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.profile import Profile


class AuthEpochGuard:
    """Process-local reuse detector; persistence lives on `Profile.auth_epoch`."""

    def __init__(self) -> None:
        self._stale_seen: set[tuple[str, int]] = set()
        self._untrusted: set[str] = set()

    def assert_blob(self, profile_id: str, *, current_epoch: int, blob_epoch: int) -> None:
        if blob_epoch == current_epoch:
            return
        key = (profile_id, blob_epoch)
        if blob_epoch < current_epoch:
            if key in self._stale_seen:
                raise PageHandError(
                    ErrorCode.AUTH_CONFLICT,
                    "a revoked pre-rotation snapshot was reused; re-authenticate",
                    details={
                        "profile_id": profile_id,
                        "blob_epoch": blob_epoch,
                        "auth_epoch": current_epoch,
                        "reason": "replay_of_revoked_snapshot",
                    },
                )
            self._stale_seen.add(key)
            raise PageHandError(
                ErrorCode.AUTH_STALE,
                "restored auth evidence predates the current rotation; re-authenticate",
                details={
                    "profile_id": profile_id,
                    "blob_epoch": blob_epoch,
                    "auth_epoch": current_epoch,
                    "reauth_required": True,
                },
            )
        raise PageHandError(
            ErrorCode.AUTH_STALE,
            "snapshot auth epoch is ahead of the profile; refusing to guess",
            details={
                "profile_id": profile_id,
                "blob_epoch": blob_epoch,
                "auth_epoch": current_epoch,
            },
        )

    def assert_recoverable(self, profile_id: str, *, current_epoch: int, blob_epoch: int) -> None:
        """A rotation over an existing vault keeps that state untrusted until reauth."""
        if profile_id in self._untrusted:
            key = (profile_id, blob_epoch)
            if key in self._stale_seen:
                raise PageHandError(
                    ErrorCode.AUTH_CONFLICT,
                    "quarantined state was requested again; re-authenticate",
                    details={
                        "profile_id": profile_id,
                        "blob_epoch": blob_epoch,
                        "auth_epoch": current_epoch,
                        "reason": "replay_of_quarantined_state",
                    },
                )
            self._stale_seen.add(key)
            raise PageHandError(
                ErrorCode.AUTH_STALE,
                "profile state is quarantined after rotation; re-authenticate",
                details={
                    "profile_id": profile_id,
                    "blob_epoch": blob_epoch,
                    "auth_epoch": current_epoch,
                    "reauth_required": True,
                },
            )
        self.assert_blob(profile_id, current_epoch=current_epoch, blob_epoch=blob_epoch)

    def assert_cloneable(self, profile: Profile, *, blob_epoch: int) -> None:
        self.assert_blob(
            profile.profile_id,
            current_epoch=profile.auth_epoch,
            blob_epoch=blob_epoch,
        )
        if profile.auth_epoch > 0:
            raise PageHandError(
                ErrorCode.AUTH_CONFLICT,
                "a rotating-auth profile cannot be cloned; re-authenticate instead",
                details={
                    "profile_id": profile.profile_id,
                    "auth_epoch": profile.auth_epoch,
                    "reason": "rotating_auth_clone_refused",
                },
            )

    def rotated(self, profile_id: str) -> None:
        for key in [item for item in self._stale_seen if item[0] == profile_id]:
            self._stale_seen.discard(key)

    def untrust(self, profile_id: str) -> None:
        """Rotation over existing vault state keeps recovery refused until reauth."""
        self._untrusted.add(profile_id)

    def forget(self, profile_id: str) -> None:
        self._untrusted.discard(profile_id)
        for key in [item for item in self._stale_seen if item[0] == profile_id]:
            self._stale_seen.discard(key)


__all__ = ["AuthEpochGuard"]
