"""Local secret source — env or jailed file; the value never enters tool args."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

from pagehand.adapters.fs.secure_file import default_secure_file, verify_private_leaf
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secret import MAX_SECRET_VALUE_BYTES, validate_ref
from pagehand.domain.secure_file import FileKind
from pagehand.ports.secure_file import SecureFile

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
DEFAULT_ENV_PREFIX = "PAGEHAND_SECRET_"
FORBIDDEN_ENV = frozenset(
    {
        "PAGEHAND_MASTER_KEY",
        "PAGEHAND_PASSPHRASE",
        "PAGEHAND_DEV_KEYS",
    }
)


class LocalSecretSource:
    def __init__(
        self,
        env: Mapping[str, str],
        root: Path,
        *,
        env_prefix: str = DEFAULT_ENV_PREFIX,
        secure: SecureFile | None = None,
    ) -> None:
        self._env = env
        self._root = root
        self._prefix = env_prefix or DEFAULT_ENV_PREFIX
        self._secure = secure or default_secure_file()

    def resolve(self, *, source: str, ref: str) -> bytes:
        kind = source.strip().lower()
        if kind == "env":
            name = validate_ref(ref)
            self._check_env_ref(name)
            value = self._env.get(name, "")
            if not value:
                raise PageHandError(
                    ErrorCode.SECRET_HANDLE_INVALID,
                    "secret environment variable is empty",
                    details={"param": name},
                )
            data = value.encode("utf-8")
        elif kind == "file":
            data = self._read_file(ref)
        elif kind == "prompt":
            raise PageHandError(
                ErrorCode.HANDOFF_UNAVAILABLE,
                "interactive secret prompt is not available in this process",
            )
        else:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "secret source must be env or file",
                details={"param": "source", "allowed": ["env", "file"]},
            )
        if len(data) > MAX_SECRET_VALUE_BYTES:
            raise PageHandError(
                ErrorCode.STORAGE_TOO_LARGE,
                "secret value exceeds the handle cap",
                details={"bytes": len(data), "limit": MAX_SECRET_VALUE_BYTES},
            )
        return data

    def _check_env_ref(self, name: str) -> None:
        upper = name.upper()
        if upper in FORBIDDEN_ENV:
            raise PageHandError(
                ErrorCode.POLICY_BLOCKED,
                "secret source refuses master/passphrase environment names",
                details={"param": "name", "reason": "operator_secret_forbidden"},
            )
        if not name.startswith(self._prefix):
            raise PageHandError(
                ErrorCode.POLICY_BLOCKED,
                "secret environment name is outside the operator allowlist prefix",
                details={"param": "name", "prefix": self._prefix},
            )

    def _read_file(self, ref: str) -> bytes:
        target = self._target(ref)
        if not target.exists():
            raise PageHandError(
                ErrorCode.SECRET_HANDLE_INVALID,
                "secret file does not exist",
                details={"param": "name"},
            )
        # Read-path gate: an unproven mode/DACL is never read. The single owner
        # (adapters/fs/secure_file.verify_private_leaf) raises
        # ARTIFACT_PERMISSION_UNVERIFIED before any byte reaches the caller.
        verify_private_leaf(self._secure, target)
        try:
            return target.read_bytes()
        except OSError as exc:
            raise PageHandError(
                ErrorCode.SECRET_HANDLE_INVALID,
                "secret file could not be read",
                details={"reason": type(exc).__name__},
            ) from exc

    def _target(self, ref: str) -> Path:
        if isinstance(ref, str) and (".." in ref or "/" in ref or "\\" in ref):
            raise PageHandError(
                ErrorCode.POLICY_BLOCKED,
                "secret file path escapes its root",
                details={"param": "name"},
            )
        if not isinstance(ref, str) or _NAME.fullmatch(ref) is None:
            raise PageHandError(
                ErrorCode.TOOL_ACTION_INVALID,
                "secret file name must be a safe leaf",
                details={"param": "name"},
            )
        root = self._root.resolve()
        self._secure.harden(root, FileKind.DIR)
        target = (self._root / ref).resolve()
        if target.parent != root:
            raise PageHandError(
                ErrorCode.POLICY_BLOCKED,
                "secret file path escapes its root",
                details={"param": "name"},
            )
        return target
