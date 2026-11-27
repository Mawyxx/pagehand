"""Idempotency ledger — keyed hashes and status only, never values."""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any


class IdempotencyStore:
    def __init__(self, secret: bytes) -> None:
        self._secret = secret
        self._seen: dict[str, dict[str, Any]] = {}

    def _hash(self, key: str, payload: dict[str, Any]) -> str:
        raw = json.dumps({"key": key, "payload": payload}, sort_keys=True, separators=(",", ":"))
        return hmac.new(self._secret, raw.encode("utf-8"), hashlib.sha256).hexdigest()

    def get(self, key: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        return self._seen.get(self._hash(key, payload))

    def put(self, key: str, payload: dict[str, Any], status: dict[str, Any]) -> None:
        self._seen[self._hash(key, payload)] = status
