"""Persistent profile home — one jailed directory per profile, verified private."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from pagehand.adapters.fs.secure_file import default_secure_file
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secure_file import DIR_MODE, FileKind, permission_unverified
from pagehand.ports.secure_file import FileSecurity, SecureFile

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")


class FsProfileHome:
    def __init__(self, root: Path, *, secure: SecureFile | None = None) -> None:
        self._root = root
        self._secure = secure or default_secure_file()
        self._security = FileSecurity(
            mechanism=self._secure.facts().mechanism,
            requested=DIR_MODE,
            verified=False,
            mode=None,
            aces=(),
            reason="no profile home has been verified yet",
        )

    def security_facts(self) -> FileSecurity:
        """The last created profile directory's read-back facts."""
        return self._security

    def ensure(self, profile_id: str) -> str:
        target = self._target(profile_id)
        self._security = self._secure.harden(target, FileKind.DIR)
        return str(target)

    def exists(self, profile_id: str) -> bool:
        return self._target(profile_id).is_dir()

    def remove(self, profile_id: str) -> None:
        target = self._target(profile_id)
        if target.is_dir():
            for child in sorted(target.rglob("*"), reverse=True):
                child.unlink() if child.is_file() else child.rmdir()
            target.rmdir()

    def copy(self, source_id: str, target_id: str) -> str:
        source = self._target(source_id)
        target = self._target(target_id)
        if not source.is_dir():
            raise PageHandError(
                ErrorCode.PROFILE_NOT_FOUND,
                "persistent context directory is missing",
                details={"profile_id": source_id},
            )
        if target.exists():
            raise PageHandError(
                ErrorCode.PROFILE_CONFLICT,
                "persistent context directory already exists",
                details={"profile_id": target_id},
            )
        shutil.copytree(source, target)
        try:
            security = self._secure.harden(target, FileKind.DIR)
            if not security.verified:
                raise permission_unverified(
                    security.reason or "copied profile protection is unproven",
                    path=str(target),
                )
            security = self._secure.verify(target)
            if not security.verified:
                raise permission_unverified(
                    security.reason or "copied profile protection is unproven",
                    path=str(target),
                )
        except BaseException:
            # A copy whose protection cannot be proven must not survive (fail closed).
            shutil.rmtree(target, ignore_errors=True)
            raise
        self._security = security
        return str(target)

    def _target(self, profile_id: str) -> Path:
        if not isinstance(profile_id, str) or _NAME.fullmatch(profile_id) is None:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "profile id is not a safe directory name",
                details={"param": "profile_id", "max": 64},
            )
        root = self._root.resolve()
        target = (self._root / profile_id).resolve()
        if target.parent != root:
            raise PageHandError(
                ErrorCode.POLICY_BLOCKED,
                "profile home escapes its root",
                details={"param": "profile_id"},
            )
        return target
