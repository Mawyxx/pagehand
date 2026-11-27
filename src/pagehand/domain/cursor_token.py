"""Opaque cursor token codec — one owner for base64url JSON cursors (A39/A42).

Every cursor in the runtime shares the same envelope rules: bounded length,
URL-safe base64, one compact JSON object. Callers own only their payload fields
and their named error; the token codec never invents a second format.
"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Mapping

MAX_CURSOR_CHARS = 4_096


def encode_token(payload: Mapping[str, object]) -> str:
    """Compact, URL-safe, deterministic token for one cursor payload."""
    raw = json.dumps(dict(payload), separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode()


def decode_token(value: object, *, max_chars: int = MAX_CURSOR_CHARS) -> dict[str, object] | None:
    """Decode a token to its JSON object; ``None`` means the token is unusable."""
    if not isinstance(value, str) or not value or len(value) > max_chars:
        return None
    try:
        decoded = base64.urlsafe_b64decode(value.encode())
        data = json.loads(decoded)
    except (ValueError, TypeError, binascii.Error):
        return None
    return data if isinstance(data, dict) else None


__all__ = ["MAX_CURSOR_CHARS", "decode_token", "encode_token"]
