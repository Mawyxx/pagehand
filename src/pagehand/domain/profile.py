"""Profile lifecycle — the single owner of created|archived|deleted and status.

Why: a profile's *status* is derived (a live session makes it active); it is never
persisted. Persisting `active` would outlive the process and survive a crash as a
lie. Lifecycle transitions are entity methods so a caller cannot assign a state.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from enum import StrEnum

from pagehand.domain.errors import ErrorCode, PageHandError

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")


class Lifecycle(StrEnum):
    CREATED = "created"
    ARCHIVED = "archived"
    DELETED = "deleted"


class ProfileStatus(StrEnum):
    CREATED = "created"
    ACTIVE = "active"
    SUSPENDED = "suspended"


def validate_name(name: str) -> str:
    if not isinstance(name, str) or _NAME.fullmatch(name) is None:
        raise PageHandError(
            ErrorCode.TOOL_ACTION_INVALID,
            "profile name must be 1-64 safe characters",
            details={"param": "profile_name", "max": 64},
        )
    return name


@dataclass(frozen=True, slots=True)
class Profile:
    profile_id: str
    name: str
    lifecycle: Lifecycle
    created_ms: int
    updated_ms: int
    archived_ms: int | None = None
    # Bumped when rotating credentials are replaced. A checkpoint carries the
    # epoch it was written under; see `domain.auth_epoch` (T-390).
    auth_epoch: int = 0

    def status(self, *, live: bool) -> ProfileStatus:
        if self.lifecycle is Lifecycle.ARCHIVED:
            return ProfileStatus.SUSPENDED
        if self.lifecycle is Lifecycle.DELETED:
            raise PageHandError(
                ErrorCode.PROFILE_NOT_FOUND,
                "profile was deleted",
                details={"profile_id": self.profile_id},
            )
        return ProfileStatus.ACTIVE if live else ProfileStatus.CREATED

    def ensure_openable(self) -> None:
        if self.lifecycle is Lifecycle.ARCHIVED:
            raise PageHandError(
                ErrorCode.PROFILE_ARCHIVED,
                "profile is archived",
                details={"profile_id": self.profile_id, "lifecycle": self.lifecycle.value},
            )
        if self.lifecycle is Lifecycle.DELETED:
            raise PageHandError(
                ErrorCode.PROFILE_ARCHIVED,
                "profile was deleted",
                details={"profile_id": self.profile_id, "lifecycle": self.lifecycle.value},
            )

    def archive(self, now_ms: int) -> Profile:
        if self.lifecycle is not Lifecycle.CREATED:
            raise PageHandError(
                ErrorCode.PROFILE_ARCHIVED,
                "profile is not archiveable from its current lifecycle",
                details={"profile_id": self.profile_id, "lifecycle": self.lifecycle.value},
            )
        return replace(
            self,
            lifecycle=Lifecycle.ARCHIVED,
            updated_ms=now_ms,
            archived_ms=now_ms,
        )

    def delete(self, now_ms: int) -> Profile:
        if self.lifecycle is Lifecycle.DELETED:
            raise PageHandError(
                ErrorCode.PROFILE_CONFLICT,
                "profile is already deleted",
                details={"profile_id": self.profile_id, "lifecycle": self.lifecycle.value},
            )
        return replace(self, lifecycle=Lifecycle.DELETED, updated_ms=now_ms)

    def rotate_auth(self, now_ms: int) -> Profile:
        """Advance the auth epoch; every older checkpoint becomes stale."""
        if self.lifecycle is not Lifecycle.CREATED:
            raise PageHandError(
                ErrorCode.PROFILE_ARCHIVED,
                "only a live profile can rotate auth evidence",
                details={"profile_id": self.profile_id, "lifecycle": self.lifecycle.value},
            )
        return replace(self, auth_epoch=self.auth_epoch + 1, updated_ms=now_ms)
