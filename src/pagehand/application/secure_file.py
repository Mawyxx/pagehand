"""Application owner for verified file protection — policy re-export + publish gate.

The pure policy (modes, ACL allowlist, error mapping) lives in
``domain/secure_file.py``; this module is the application-side owner because the
layer law forbids adapters importing application (K1). It re-exports that one owner
and adds the port-injected gate that refuses to publish an unproven path.
"""

from __future__ import annotations

from pathlib import Path

from pagehand.domain.secure_file import (
    ADMINISTRATORS_SID,
    DIR_MODE,
    FILE_ALL_ACCESS,
    FILE_MODE,
    SYSTEM_SID,
    AclAce,
    AclPlan,
    FileKind,
    acl_is_private,
    mode_is_private,
    permission_unverified,
    posix_mode,
    private_acl,
)
from pagehand.ports.secure_file import BackendFacts, FileSecurity, SecureFile


class SecureFileGuard:
    """The one publish gate: a path is returned only after the backend re-verifies it.

    The writer already hardens and verifies after write; this second, independent
    read-back is the application cut that keeps a compromised or racing writer from
    handing an unproven path to a tool result.
    """

    def __init__(self, secure: SecureFile) -> None:
        self._secure = secure

    def facts(self) -> BackendFacts:
        return self._secure.facts()

    def harden(self, path: Path, kind: FileKind) -> FileSecurity:
        return self._secure.harden(path, kind)

    def prove(self, path: Path, kind: FileKind) -> FileSecurity:
        security = self._secure.verify(path)
        observed = FileKind.DIR if path.is_dir() else FileKind.FILE
        if not security.verified:
            raise permission_unverified(security.reason or "protection is unproven", path=str(path))
        if observed != kind:
            raise permission_unverified(
                f"path kind is {observed.value}, not the requested {kind.value}", path=str(path)
            )
        return security


__all__ = [
    "ADMINISTRATORS_SID",
    "DIR_MODE",
    "FILE_ALL_ACCESS",
    "FILE_MODE",
    "SYSTEM_SID",
    "AclAce",
    "AclPlan",
    "FileKind",
    "SecureFileGuard",
    "acl_is_private",
    "mode_is_private",
    "permission_unverified",
    "posix_mode",
    "private_acl",
]
