"""Master-key file — AEAD-sealed read/create with verified leaf protection.

Read path owner: the leaf is verified before its bytes are consumed
(``verify_private_leaf`` → ``ARTIFACT_PERMISSION_UNVERIFIED``). The backend maps a
refusal to its availability contract (``KEY_BACKEND_UNAVAILABLE`` on use) so a
master file with an unproven mode/DACL is never decrypted.
"""

from __future__ import annotations

import os
from pathlib import Path

from pagehand.adapters.crypto.aead import open_, seal
from pagehand.adapters.fs.secure_file import discard, verify_private_leaf
from pagehand.domain.errors import PageHandError
from pagehand.domain.keys import FILE_CONTEXT, KEY_BYTES, NONCE_BYTES
from pagehand.domain.secure_file import FileKind
from pagehand.ports.secure_file import SecureFile

UNREADABLE = "key file is unreadable or corrupt"


def read_sealed(path: Path, env_key: bytes, secure: SecureFile) -> tuple[bytes, str]:
    """Decrypt the sealed master; ``(b"", reason)`` is a fail-closed outcome."""
    if not path.exists():
        return create_sealed(path, env_key, secure), ""
    try:
        verify_private_leaf(secure, path)
    except PageHandError as exc:
        detail = exc.details.get("reason", "")
        return b"", f"key file protection is unverified: {detail}"
    try:
        blob = path.read_bytes()
    except OSError:
        return b"", UNREADABLE
    if len(blob) <= NONCE_BYTES:
        return b"", UNREADABLE
    try:
        master = open_(env_key, blob[:NONCE_BYTES], blob[NONCE_BYTES:], aad=FILE_CONTEXT)
    except PageHandError:
        return b"", UNREADABLE
    return master, ""


def create_sealed(path: Path, env_key: bytes, secure: SecureFile) -> bytes:
    """Create the master 0600/protected before sealing; ``b""`` means unproven."""
    master = os.urandom(KEY_BYTES)
    nonce, ciphertext = seal(env_key, master, aad=FILE_CONTEXT)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        secure.harden(path.parent, FileKind.DIR)
        secure.harden(path, FileKind.FILE)
        with path.open("wb") as stream:
            stream.write(nonce + ciphertext)
        security = secure.verify(path)
        if not security.verified:
            discard(path)
            return b""
    except (PageHandError, OSError):
        discard(path)
        return b""
    return master


__all__ = ["UNREADABLE", "create_sealed", "read_sealed"]
