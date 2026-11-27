"""Pure secure-file policy — POSIX modes, Windows ACL allowlist, fail-closed mapping.

Why domain: the policy has no I/O and both the POSIX and Windows adapters must call
the same owner (K1: adapters may depend on domain, never on application). The
application facade in ``application/secure_file.py`` re-exports this owner and adds
the port-injected gate; nothing is copied.

The Windows policy is *not* "0600 equivalence": NTFS has no owner-only mode bit. The
floor is a protected DACL whose every ACE is an explicit full-control grant to the
owner, LOCAL SYSTEM (``S-1-5-18``) and Administrators (``S-1-5-32-544``). A DACL
that still inherits an ACE, grants another trustee, or lacks a full grant is not
private and the writer must fail closed.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from pagehand.domain.errors import ErrorCode, PageHandError

FILE_MODE = 0o600
DIR_MODE = 0o700

FILE_ALL_ACCESS = 0x001F01FF
SYSTEM_SID = "S-1-5-18"
ADMINISTRATORS_SID = "S-1-5-32-544"


class FileKind(StrEnum):
    FILE = "file"
    DIR = "dir"


@dataclass(frozen=True, slots=True)
class AclAce:
    """One explicit ACE: trustee SID, access mask, allow/deny, inheritance flags."""

    trustee: str
    rights: int
    allow: bool
    inherited: bool = False
    inherit: bool = False


@dataclass(frozen=True, slots=True)
class AclPlan:
    """A read-back DACL the policy can judge without touching the OS."""

    owner: str
    protected: bool
    aces: tuple[AclAce, ...]
    dacl_present: bool = True

    def allowlist(self) -> tuple[str, ...]:
        """The only trustees a private DACL may name, in a stable order."""
        return (self.owner, SYSTEM_SID, ADMINISTRATORS_SID)


def posix_mode(kind: FileKind) -> int:
    """The one mode owner: 0600 for files, 0700 for directories."""
    return DIR_MODE if kind is FileKind.DIR else FILE_MODE


def mode_is_private(mode: int, kind: FileKind) -> bool:
    """Exact-mode check: extra group/other bits are a failure, not a warning."""
    return mode == posix_mode(kind)


def private_acl(
    owner: str,
    *,
    system: str = SYSTEM_SID,
    administrators: str = ADMINISTRATORS_SID,
    inherit: bool = False,
) -> AclPlan:
    """Build the protected DACL the Windows backend writes: three full grants.

    ``inherit`` marks the ACEs as container/object-inheritable. Directories use it so
    existing children keep the owner/SYSTEM/Administrators floor after the parent's
    DACL stops inheriting; files never need it.
    """
    return AclPlan(
        owner=owner,
        protected=True,
        aces=(
            AclAce(trustee=owner, rights=FILE_ALL_ACCESS, allow=True, inherit=inherit),
            AclAce(trustee=system, rights=FILE_ALL_ACCESS, allow=True, inherit=inherit),
            AclAce(
                trustee=administrators,
                rights=FILE_ALL_ACCESS,
                allow=True,
                inherit=inherit,
            ),
        ),
    )


def acl_is_private(plan: AclPlan) -> bool:
    """True only for a protected, inheritance-free, allowlist-only full grant set."""
    if not plan.dacl_present or not plan.protected:
        return False
    allowed = set(plan.allowlist())
    if any(ace.inherited for ace in plan.aces):
        return False
    granted: dict[str, int] = {}
    for ace in plan.aces:
        if not ace.allow or ace.trustee not in allowed:
            return False
        granted[ace.trustee] = granted.get(ace.trustee, 0) | ace.rights
    return all(granted.get(trustee) == FILE_ALL_ACCESS for trustee in plan.allowlist())


def permission_unverified(reason: str, *, path: str | None = None) -> PageHandError:
    """Map every unproven-protection outcome to one named, fail-closed error."""
    details: dict[str, object] = {"reason": reason}
    if path is not None:
        details["path"] = path
    return PageHandError(
        ErrorCode.ARTIFACT_PERMISSION_UNVERIFIED,
        "file protection could not be verified",
        details=details,
    )


__all__ = [
    "ADMINISTRATORS_SID",
    "DIR_MODE",
    "FILE_ALL_ACCESS",
    "FILE_MODE",
    "SYSTEM_SID",
    "AclAce",
    "AclPlan",
    "FileKind",
    "acl_is_private",
    "mode_is_private",
    "permission_unverified",
    "posix_mode",
    "private_acl",
]
