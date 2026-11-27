"""Windows secure-file backend — protected DACL, re-read and verified.

Policy (not "0600 equivalence"): NTFS has no owner-only mode bit, so the floor is a
DACL protected from inheritance whose only ACEs are explicit FILE_ALL_ACCESS grants
to the owner, LOCAL SYSTEM and Administrators. Anything else — inherited ACE, extra
trustee, deny ACE, missing full grant, non-NTFS volume, unreadable descriptor — is
unproven protection and fails closed with ARTIFACT_PERMISSION_UNVERIFIED.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from pagehand.domain.secure_file import (
    ADMINISTRATORS_SID,
    FILE_ALL_ACCESS,
    SYSTEM_SID,
    AclAce,
    AclPlan,
    FileKind,
    acl_is_private,
    permission_unverified,
    private_acl,
)
from pagehand.ports.secure_file import BackendFacts, FileSecurity

MECHANISM = "windows_acl"


class NativeAcl(Protocol):
    """The narrow native surface; `CtypesAcl` implements it, tests inject a fake."""

    def filesystem(self, path: Path) -> str: ...

    def read(self, path: Path) -> AclPlan: ...

    def write(self, path: Path, plan: AclPlan) -> None: ...

    def sid(self, account: str) -> str: ...


class WindowsAclSecureFile:
    def __init__(self, native: NativeAcl | None = None) -> None:
        self._native = native if native is not None else _default_native()

    def facts(self) -> BackendFacts:
        try:
            filesystem = self._native.filesystem(Path.cwd())
        except Exception as exc:  # native layer's own failure class
            return BackendFacts(mechanism=MECHANISM, available=False, detail=str(exc))
        available = filesystem == "NTFS"
        detail = f"filesystem={filesystem}" if available else f"{filesystem} has no ACL support"
        return BackendFacts(mechanism=MECHANISM, available=available, detail=detail)

    def harden(self, path: Path, kind: FileKind) -> FileSecurity:
        existed = path.exists()
        try:
            self._ensure_path(path, kind)
            self._require_ntfs(path)
            plan = self._private_plan(path, kind)
            try:
                self._native.write(path, plan)
            except Exception as exc:  # native layer's own failure class
                raise permission_unverified(str(exc), path=str(path)) from exc
            security = self.verify(path)
            if not security.verified:
                raise permission_unverified(
                    security.reason or "DACL remains non-private", path=str(path)
                )
        except BaseException:
            self._remove_created(path, kind, existed)
            raise
        return security

    @staticmethod
    def _remove_created(path: Path, kind: FileKind, existed: bool) -> None:
        """A path this call created must not survive an unproven protection."""
        if existed:
            return
        try:
            if kind is FileKind.DIR:
                path.rmdir()
            else:
                path.unlink(missing_ok=True)
        except OSError:
            return

    def verify(self, path: Path) -> FileSecurity:
        try:
            plan = self._native.read(path)
        except Exception as exc:  # native layer's own failure class
            raise permission_unverified(str(exc), path=str(path)) from exc
        private = acl_is_private(plan)
        return FileSecurity(
            mechanism=MECHANISM,
            requested=FILE_ALL_ACCESS,
            verified=private,
            mode=None,
            aces=tuple(_label(ace) for ace in plan.aces),
            reason=None if private else _reason(plan),
        )

    def _ensure_path(self, path: Path, kind: FileKind) -> None:
        if kind is FileKind.DIR:
            path.mkdir(parents=True, exist_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch(exist_ok=True)

    def _require_ntfs(self, path: Path) -> None:
        try:
            filesystem = self._native.filesystem(path)
        except Exception as exc:  # native layer's own failure class
            raise permission_unverified(str(exc), path=str(path)) from exc
        if filesystem != "NTFS":
            raise permission_unverified(
                f"filesystem {filesystem} cannot carry a verified DACL", path=str(path)
            )

    def _private_plan(self, path: Path, kind: FileKind) -> AclPlan:
        try:
            owner = self._native.read(path).owner
            system = self._native.sid(SYSTEM_SID)
            administrators = self._native.sid(ADMINISTRATORS_SID)
        except Exception as exc:  # native layer's own failure class
            raise permission_unverified(
                f"trustee SID lookup failed: {exc}", path=str(path)
            ) from exc
        if not owner:
            raise permission_unverified("the file has no readable owner SID", path=str(path))
        return private_acl(
            owner,
            system=system,
            administrators=administrators,
            inherit=kind is FileKind.DIR,
        )


def _label(ace: AclAce) -> str:
    mode = "ALLOW" if ace.allow else "DENY"
    inherited = "inherited" if ace.inherited else "explicit"
    return f"{ace.trustee}:{int(ace.rights):08x}:{mode}:{inherited}"


def _reason(plan: AclPlan) -> str:
    if not plan.dacl_present:
        return "the file has no DACL (everyone is allowed)"
    if not plan.protected:
        return "the DACL is not protected from inheritance"
    inherited = sum(1 for ace in plan.aces if ace.inherited)
    if inherited:
        return f"{inherited} inherited ACE(s) remain"
    allowed = set(plan.allowlist())
    strangers = sorted({ace.trustee for ace in plan.aces if ace.trustee not in allowed})
    if strangers:
        return f"unexpected trustee(s): {', '.join(strangers)}"
    missing = [
        trustee
        for trustee in plan.allowlist()
        if not any(
            ace.trustee == trustee and ace.allow and ace.rights == FILE_ALL_ACCESS
            for ace in plan.aces
        )
    ]
    return f"missing full-control grant(s): {', '.join(missing)}"


def _default_native() -> NativeAcl:
    from pagehand.adapters.win.acl_native import CtypesAcl

    return CtypesAcl()


__all__ = ["MECHANISM", "NativeAcl", "WindowsAclSecureFile"]
