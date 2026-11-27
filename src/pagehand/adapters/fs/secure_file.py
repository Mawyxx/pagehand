"""Filesystem secure-file backend — real POSIX modes, verified after write.

This is the only module (with the Windows backend) allowed to change file modes.
It never trusts the requested mode: after applying it, the owner reads ``os.stat``
back and the caller must receive ``FileSecurity.verified is True``. A mismatch is a
named ``ARTIFACT_PERMISSION_UNVERIFIED`` failure, and the writer removes the
temp/partial leaf before propagating it (fail closed, never publish an unproven path).
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

from pagehand.domain.secure_file import (
    DIR_MODE,
    FILE_MODE,
    FileKind,
    mode_is_private,
    permission_unverified,
    posix_mode,
)
from pagehand.ports.secure_file import BackendFacts, FileSecurity, SecureFile

MECHANISM = "posix_mode"


class PosixSecureFile:
    """POSIX owner: 0600 file / 0700 dir, applied through a descriptor then verified."""

    def __init__(self, mechanism: str = MECHANISM) -> None:
        self._mechanism = mechanism

    def facts(self) -> BackendFacts:
        available = os.name == "posix"
        detail = (
            "POSIX mode bits available"
            if available
            else "POSIX mode bits are not enforceable on this platform"
        )
        return BackendFacts(mechanism=self._mechanism, available=available, detail=detail)

    def harden(self, path: Path, kind: FileKind) -> FileSecurity:
        mode = posix_mode(kind)
        existed = path.exists()
        try:
            self._create(path, kind, mode)
            self._apply(path, kind, mode)
            security = self.verify(path)
            if not security.verified:
                raise permission_unverified(
                    security.reason or "mode differs from the policy", path=str(path)
                )
        except OSError as exc:
            self._remove_created(path, kind, existed)
            raise permission_unverified(exc.strerror or str(exc), path=str(path)) from exc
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
        """Read the mode back; a mismatch is a truthful fact, not a silent pass."""
        try:
            info = path.stat()
        except OSError as exc:
            raise permission_unverified(exc.strerror or str(exc), path=str(path)) from exc
        kind = FileKind.DIR if stat.S_ISDIR(info.st_mode) else FileKind.FILE
        observed = stat.S_IMODE(info.st_mode)
        expected = posix_mode(kind)
        private = mode_is_private(observed, kind)
        return FileSecurity(
            mechanism=self._mechanism,
            requested=expected,
            verified=private,
            mode=observed,
            aces=(),
            reason=None
            if private
            else f"mode {observed:04o} is not private for {kind.value} (want {expected:04o})",
        )

    def _create(self, path: Path, kind: FileKind, mode: int) -> None:
        if kind is FileKind.DIR:
            path.mkdir(parents=True, exist_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            return
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        os.close(descriptor)

    def _apply(self, path: Path, kind: FileKind, mode: int) -> None:
        if kind is FileKind.DIR:
            path.chmod(mode)
            return
        descriptor = os.open(path, os.O_WRONLY)
        try:
            fchmod = getattr(os, "fchmod", None)
            if callable(fchmod):
                fchmod(descriptor, mode)
            else:
                path.chmod(mode)
        finally:
            os.close(descriptor)


def discard(*paths: Path) -> None:
    """Best-effort removal of a temp/partial leaf after a security failure."""
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            continue


def unverified_fact(secure: SecureFile, requested: int, reason: str) -> FileSecurity:
    """A truthful pre-write fact: mechanism known, protection not yet proven."""
    return FileSecurity(
        mechanism=secure.facts().mechanism,
        requested=requested,
        verified=False,
        mode=None,
        aces=(),
        reason=reason,
    )


def verify_private_leaf(secure: SecureFile, path: Path) -> FileSecurity:
    """Read-path gate: prove the leaf before a reader consumes its bytes.

    This is the one owner of "refuse to read an unproven leaf". Readers
    (master-key load, secret-file resolve) call it before ``read_bytes``; an
    unverified mode/DACL is ``ARTIFACT_PERMISSION_UNVERIFIED`` (fail closed).
    """
    security = secure.verify(path)
    if not security.verified:
        raise permission_unverified(
            security.reason or "protection is unproven before read", path=str(path)
        )
    return security


def open_secure_file() -> SecureFile:
    """Select the one backend for this platform; never fall back to plain files."""
    if os.name == "nt":
        from pagehand.adapters.win.acl_backend import WindowsAclSecureFile

        return WindowsAclSecureFile()
    return PosixSecureFile()


def default_secure_file() -> SecureFile:
    """Every direct adapter construction gets the same platform selection."""
    return open_secure_file()


__all__ = [
    "DIR_MODE",
    "FILE_MODE",
    "MECHANISM",
    "PosixSecureFile",
    "default_secure_file",
    "discard",
    "open_secure_file",
    "unverified_fact",
    "verify_private_leaf",
]
