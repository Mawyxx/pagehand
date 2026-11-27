"""AEAD primitives — AES-256-GCM with standard KDFs; no home-made crypto."""

from __future__ import annotations

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.keys import KEY_BYTES, NONCE_BYTES

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1


def derive_master(secret: bytes, salt: bytes) -> bytes:
    if len(secret) < KEY_BYTES:
        raise PageHandError(ErrorCode.CONFIG_INVALID, "master secret is shorter than 32 bytes")
    return _scrypt(secret, salt)


def derive_passphrase(secret: bytes, salt: bytes) -> bytes:
    if len(secret) < 8:
        raise PageHandError(ErrorCode.CONFIG_INVALID, "bundle passphrase is too short")
    return _scrypt(secret, salt)


def _scrypt(secret: bytes, salt: bytes) -> bytes:
    return Scrypt(salt=salt, length=KEY_BYTES, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(secret)


def derive_key(master: bytes, info: bytes) -> bytes:
    _require_key(master)
    return HKDF(algorithm=hashes.SHA256(), length=KEY_BYTES, salt=None, info=info).derive(master)


def seal(
    key: bytes, plaintext: bytes, *, aad: bytes, nonce: bytes | None = None
) -> tuple[bytes, bytes]:
    _require_key(key)
    chosen = nonce if nonce is not None else _random_nonce()
    if len(chosen) != NONCE_BYTES:
        raise PageHandError(ErrorCode.KEY_MISMATCH, "nonce must be 12 bytes")
    return chosen, AESGCM(key).encrypt(chosen, plaintext, aad)


def open_(key: bytes, nonce: bytes, ciphertext: bytes, *, aad: bytes) -> bytes:
    _require_key(key)
    if len(nonce) != NONCE_BYTES:
        raise PageHandError(ErrorCode.KEY_MISMATCH, "nonce must be 12 bytes")
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, aad)
    except InvalidTag as exc:
        raise PageHandError(ErrorCode.KEY_MISMATCH, "ciphertext failed authentication") from exc


def _require_key(key: bytes) -> None:
    if len(key) != KEY_BYTES:
        raise PageHandError(
            ErrorCode.KEY_MISMATCH,
            "AES-256-GCM requires a 32-byte key",
            details={"bytes": len(key)},
        )


def _random_nonce() -> bytes:
    from os import urandom

    return urandom(NONCE_BYTES)
