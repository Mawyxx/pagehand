"""Key backend chain — keyring -> encrypted file -> dev env, fail closed otherwise."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from keyring.errors import KeyringError

from pagehand.adapters.crypto.backends import (
    PRODUCTION,
    EncryptedFileBackend,
    EnvBackend,
    GetPassword,
    KeyringBackend,
    MasterBackend,
    decode_secret,
)
from pagehand.domain.config_guard import assert_safe_env
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.secure_file import SecureFile

_decode_secret = decode_secret

__all__ = [
    "EncryptedFileBackend",
    "EnvBackend",
    "KeyringBackend",
    "MasterBackend",
    "build_backend",
    "default_get_password",
]


def default_get_password(service: str, user: str) -> object:
    try:
        import keyring
    except ImportError:
        return None
    try:
        return keyring.get_password(service, user)
    except (KeyringError, OSError, RuntimeError) as exc:
        raise PageHandError(
            ErrorCode.KEYRING_UNAVAILABLE,
            "keyring backend is not usable",
            details={"reason": type(exc).__name__},
        ) from exc


def build_backend(
    *,
    env: Mapping[str, str],
    key_root: Path,
    prefer: str = "auto",
    get_password: GetPassword | None = None,
    secure: SecureFile | None = None,
) -> MasterBackend:
    """Resolve the chain; every skip records a reason and no plaintext fallback exists."""
    app_env = env.get("PAGEHAND_APP_ENV", "development").strip().lower()
    assert_safe_env(env)
    reasons: list[str] = []
    if prefer in {"auto", "keyring"}:
        backend: MasterBackend = KeyringBackend(get_password or default_get_password)
        if backend.available():
            return backend
        reasons.append(f"keyring: {backend.reason()}")
        if prefer == "keyring":
            raise PageHandError(
                ErrorCode.KEYRING_UNAVAILABLE,
                "OS keyring is unavailable",
                details={"reasons": reasons},
            )
    if prefer in {"auto", "encrypted_file"}:
        backend = EncryptedFileBackend(key_root, env, secure=secure)
        if backend.available():
            return backend
        reasons.append(f"encrypted_file: {backend.reason()}")
    if prefer in {"auto", "env"} and app_env not in PRODUCTION:
        backend = EnvBackend(env)
        if backend.available():
            return backend
        reasons.append(f"env: {backend.reason()}")
    raise PageHandError(
        ErrorCode.KEY_BACKEND_UNAVAILABLE,
        "no key backend is available; refusing plaintext storage",
        details={"reasons": reasons, "prefer": prefer},
    )
