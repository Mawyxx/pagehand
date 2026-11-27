"""Concrete key backends — master material + AES-GCM wrapping, fail closed."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Mapping
from pathlib import Path

from keyring.errors import KeyringError

from pagehand.adapters.crypto.aead import derive_key, open_, seal
from pagehand.adapters.crypto.master_file import UNREADABLE, read_sealed
from pagehand.adapters.fs.secure_file import default_secure_file
from pagehand.domain.config_guard import PROTECTED_ENVS, assert_no_env_backend
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.keys import FILE_CONTEXT, KEY_BYTES, NONCE_BYTES
from pagehand.ports.secure_file import SecureFile

GetPassword = Callable[[str, str], object]
SERVICE = "pagehand"
USER = "master"
TRUTHY = {"1", "true", "yes", "on"}
PRODUCTION = PROTECTED_ENVS


def truthy(raw: str | None) -> bool:
    return raw is not None and raw.strip().lower() in TRUTHY


def decode_secret(raw: str) -> bytes:
    text = raw.strip()
    if not text:
        raise PageHandError(ErrorCode.CONFIG_INVALID, "master secret is empty")
    if len(text) == KEY_BYTES * 2:
        try:
            return bytes.fromhex(text)
        except ValueError:
            return _base64(text)
    return _base64(text)


def require_env_master(raw: str) -> bytes:
    """The encrypted-file env key must be at least 32 high-entropy bytes."""
    secret = decode_secret(raw)
    if len(secret) < KEY_BYTES:
        raise PageHandError(
            ErrorCode.CONFIG_INVALID,
            "PAGEHAND_MASTER_KEY must be at least 32 bytes for the encrypted file backend",
            details={"bytes": len(secret), "min": KEY_BYTES},
        )
    if len(set(secret)) < 16:
        raise PageHandError(
            ErrorCode.CONFIG_INVALID,
            "PAGEHAND_MASTER_KEY has insufficient entropy",
            details={"distinct_bytes": len(set(secret)), "min": 16},
        )
    return secret


def _base64(text: str) -> bytes:
    import base64

    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except ValueError as exc:
        raise PageHandError(ErrorCode.CONFIG_INVALID, "master secret is not base64/hex") from exc


def key_id_for(master: bytes, name: str) -> str:
    return hashlib.sha256(name.encode() + master).hexdigest()[:16]


class MasterBackend:
    """A master key plus AES-GCM key wrapping. Subclasses supply the master."""

    name = "master"

    def __init__(self, master: bytes, *, name: str) -> None:
        if len(master) != KEY_BYTES:
            raise PageHandError(ErrorCode.KEY_MISMATCH, "master key must be 32 bytes")
        self._master = master
        self.name = name
        self._key_id = key_id_for(master, name)

    @property
    def key_id(self) -> str:
        return self._key_id

    def available(self) -> bool:
        return True

    def reason(self) -> str:
        return "available"

    def new_dek(self) -> bytes:
        return os.urandom(KEY_BYTES)

    def wrap(self, dek: bytes, *, aad: bytes) -> tuple[str, bytes]:
        nonce, ciphertext = seal(self._master, dek, aad=aad)
        key_id = hashlib.sha256(self._key_id.encode() + nonce).hexdigest()[:16]
        return key_id, nonce + ciphertext

    def unwrap(self, wrapped: bytes, *, aad: bytes, key_id: str) -> bytes:
        if len(wrapped) <= NONCE_BYTES:
            raise PageHandError(ErrorCode.KEY_MISMATCH, "wrapped key is truncated")
        return open_(self._master, wrapped[:NONCE_BYTES], wrapped[NONCE_BYTES:], aad=aad)


class EnvBackend(MasterBackend):
    """Development-only plaintext env key; refuses to exist in production."""

    def __init__(self, env: Mapping[str, str]) -> None:
        assert_no_env_backend(env.get("PAGEHAND_APP_ENV", "development"))
        self._enabled = truthy(env.get("PAGEHAND_DEV_KEYS"))
        raw = env.get("PAGEHAND_MASTER_KEY", "")
        master = decode_secret(raw) if self._enabled and raw else b""
        if len(master) != KEY_BYTES:
            master = b""
        super().__init__(master or b"\x00" * KEY_BYTES, name="env")
        self._real = len(master) == KEY_BYTES

    def available(self) -> bool:
        return self._enabled and self._real

    def reason(self) -> str:
        if not self._enabled:
            return "PAGEHAND_DEV_KEYS is not set"
        if not self._real:
            return "PAGEHAND_MASTER_KEY is missing or not 32 bytes"
        return "available (development only)"

    def _require(self) -> None:
        if not self.available():
            raise PageHandError(ErrorCode.KEY_BACKEND_UNAVAILABLE, self.reason())

    def new_dek(self) -> bytes:
        self._require()
        return super().new_dek()

    def wrap(self, dek: bytes, *, aad: bytes) -> tuple[str, bytes]:
        self._require()
        return super().wrap(dek, aad=aad)

    def unwrap(self, wrapped: bytes, *, aad: bytes, key_id: str) -> bytes:
        self._require()
        return super().unwrap(wrapped, aad=aad, key_id=key_id)


class EncryptedFileBackend(MasterBackend):
    """Master stored as an AEAD-sealed file; the sealing key comes from the env."""

    def __init__(
        self,
        root: Path,
        env: Mapping[str, str],
        *,
        secure: SecureFile | None = None,
    ) -> None:
        raw = env.get("PAGEHAND_MASTER_KEY", "")
        self._root = root
        self._secure = secure or default_secure_file()
        self._env_key = derive_key(require_env_master(raw), FILE_CONTEXT) if raw else b""
        sealed = b""
        self._why = UNREADABLE
        if len(self._env_key) == KEY_BYTES:
            sealed, why = read_sealed(self._path(), self._env_key, self._secure)
            if why:
                self._why = why
        self._sealed = sealed
        placeholder = b"\x00" * KEY_BYTES
        super().__init__(
            self._sealed if len(self._sealed) == KEY_BYTES else placeholder,
            name="encrypted_file",
        )

    @property
    def key_id(self) -> str:
        return key_id_for(self._sealed, "encrypted_file")

    def _path(self) -> Path:
        return self._root / "master.key.enc"

    def available(self) -> bool:
        return len(self._sealed) == KEY_BYTES

    def reason(self) -> str:
        if not self._env_key:
            return "PAGEHAND_MASTER_KEY is missing; encrypted file cannot be opened"
        if not self.available():
            return self._why
        return "available"

    def _require(self) -> None:
        if not self.available():
            raise PageHandError(ErrorCode.KEY_BACKEND_UNAVAILABLE, self.reason())

    def new_dek(self) -> bytes:
        self._require()
        return super().new_dek()

    def wrap(self, dek: bytes, *, aad: bytes) -> tuple[str, bytes]:
        self._require()
        return super().wrap(dek, aad=aad)

    def unwrap(self, wrapped: bytes, *, aad: bytes, key_id: str) -> bytes:
        self._require()
        return super().unwrap(wrapped, aad=aad, key_id=key_id)


class KeyringBackend(MasterBackend):
    """OS keyring master; unavailable is a normal chain outcome, not an exception."""

    def __init__(self, get_password: GetPassword) -> None:
        self._get_password = get_password
        self._secret, self._why = self._probe()
        placeholder = b"\x00" * KEY_BYTES
        super().__init__(
            self._secret if len(self._secret) == KEY_BYTES else placeholder, name="keyring"
        )

    @property
    def key_id(self) -> str:
        return key_id_for(self._secret, "keyring")

    def _probe(self) -> tuple[bytes, str]:
        try:
            raw = self._get_password(SERVICE, USER)
        except (KeyringError, PageHandError, OSError, RuntimeError) as exc:
            return b"", f"keyring backend error: {type(exc).__name__}"
        if not isinstance(raw, str) or not raw:
            return b"", "keyring has no PAGEHAND master entry"
        try:
            master = decode_secret(raw)
        except PageHandError:
            return b"", "keyring master is not 32 bytes base64/hex"
        if len(master) != KEY_BYTES:
            return b"", "keyring master is not 32 bytes"
        return master, "available"

    def available(self) -> bool:
        return len(self._secret) == KEY_BYTES

    def reason(self) -> str:
        return self._why

    def _require(self) -> None:
        if not self.available():
            raise PageHandError(ErrorCode.KEYRING_UNAVAILABLE, self.reason())

    def new_dek(self) -> bytes:
        self._require()
        return super().new_dek()

    def wrap(self, dek: bytes, *, aad: bytes) -> tuple[str, bytes]:
        self._require()
        return super().wrap(dek, aad=aad)

    def unwrap(self, wrapped: bytes, *, aad: bytes, key_id: str) -> bytes:
        self._require()
        return super().unwrap(wrapped, aad=aad, key_id=key_id)
