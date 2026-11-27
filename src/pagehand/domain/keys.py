"""Key material domain rules — AAD context and cipher parameters (no I/O)."""

from __future__ import annotations

from pagehand.domain.errors import ErrorCode, PageHandError

KEY_BYTES = 32
NONCE_BYTES = 12
DEK_CONTEXT = b"pagehand:dek:v1"
STATE_CONTEXT = b"pagehand:state:v1"
FILE_CONTEXT = b"pagehand:keyfile:v1"


def dek_aad(profile_id: str, *, key_id: str = "") -> bytes:
    """Profile-bound AAD. `key_id` is deliberately excluded so rotation is a rewrap.

    Why: if key_id were authenticated, rotating the wrapping key would also require
    re-encrypting every ciphertext that used the old key_id.
    """
    if not profile_id:
        raise PageHandError(ErrorCode.SECRET_HANDLE_INVALID, "profile_id is required for AAD")
    return DEK_CONTEXT + b":" + profile_id.encode("utf-8")


def state_aad(profile_id: str) -> bytes:
    if not profile_id:
        raise PageHandError(ErrorCode.SECRET_HANDLE_INVALID, "profile_id is required for AAD")
    return STATE_CONTEXT + b":" + profile_id.encode("utf-8")
