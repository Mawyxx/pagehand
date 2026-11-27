"""Filesystem bundle store — one jailed leaf per bundle, verified private, atomic replace."""

from __future__ import annotations

import re
from pathlib import Path

from pagehand.adapters.fs.secure_file import default_secure_file, discard
from pagehand.domain.bundle import MAX_BUNDLE_BYTES
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secure_file import FILE_MODE, FileKind, permission_unverified
from pagehand.ports.secure_file import FileSecurity, SecureFile

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\.bin$")


class FsBundleStore:
    def __init__(self, root: Path, *, secure: SecureFile | None = None) -> None:
        self._root = root
        self._secure = secure or default_secure_file()
        self._security = FileSecurity(
            mechanism=self._secure.facts().mechanism,
            requested=FILE_MODE,
            verified=False,
            mode=None,
            aces=(),
            reason="no bundle write has been verified yet",
        )

    def security_facts(self) -> FileSecurity:
        """The last published bundle's read-back facts."""
        return self._security

    @property
    def root(self) -> Path:
        return self._root

    def write(self, name: str, data: bytes) -> str:
        if len(data) > MAX_BUNDLE_BYTES:
            raise PageHandError(
                ErrorCode.STORAGE_TOO_LARGE,
                "bundle exceeds the size cap",
                details={"bytes": len(data), "limit": MAX_BUNDLE_BYTES},
            )
        target = self._target(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        self._secure.harden(target.parent, FileKind.DIR)
        temporary = target.with_name(f".{target.name}.tmp")
        published = False
        try:
            self._secure.harden(temporary, FileKind.FILE)
            with temporary.open("wb") as stream:
                stream.write(data)
            self._secure.harden(temporary, FileKind.FILE)
            temporary.replace(target)
            published = True
            security = self._secure.verify(target)
            if not security.verified:
                raise permission_unverified(
                    security.reason or "bundle protection is unproven", path=str(target)
                )
        except OSError as exc:
            discard(temporary)
            if published:
                discard(target)
            raise PageHandError(
                ErrorCode.STATE_WRITE_FAILED,
                "bundle could not be written",
                details={"reason": type(exc).__name__},
            ) from exc
        except BaseException:
            discard(temporary)
            if published:
                discard(target)
            raise
        self._security = security
        return str(target)

    def read(self, ref: str) -> bytes:
        target = self._target(ref)
        try:
            data = target.read_bytes()
        except FileNotFoundError as exc:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "bundle does not exist",
                details={"param": "bundle"},
            ) from exc
        except OSError as exc:
            raise PageHandError(
                ErrorCode.STATE_CORRUPT,
                "bundle could not be read",
                details={"reason": type(exc).__name__},
            ) from exc
        if len(data) > MAX_BUNDLE_BYTES:
            raise PageHandError(
                ErrorCode.STORAGE_TOO_LARGE,
                "bundle exceeds the size cap",
                details={"bytes": len(data), "limit": MAX_BUNDLE_BYTES},
            )
        return data

    def _target(self, name: str) -> Path:
        if isinstance(name, str) and (".." in name or "/" in name or "\\" in name):
            raise PageHandError(
                ErrorCode.POLICY_BLOCKED,
                "bundle path escapes its root",
                details={"param": "bundle"},
            )
        if not isinstance(name, str) or _NAME.fullmatch(name) is None:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "bundle name must be a safe leaf ending in .bin",
                details={"param": "bundle"},
            )
        root = self._root.resolve()
        target = (self._root / name).resolve()
        if target.parent != root:
            raise PageHandError(
                ErrorCode.POLICY_BLOCKED,
                "bundle path escapes its root",
                details={"param": "bundle"},
            )
        return target
