"""Cancellation token — one protocol shared by task and collect loops."""

from __future__ import annotations

from typing import Protocol


class CancelToken(Protocol):
    def is_set(self) -> bool: ...


def cancelled(token: CancelToken | None) -> bool:
    return token is not None and token.is_set()
