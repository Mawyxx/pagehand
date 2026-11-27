"""M3-FIX2 — auth epoch guard reuse detection and forget cleanup."""

from __future__ import annotations

import pytest

from pagehand.domain.auth_epoch import AuthEpochGuard
from pagehand.domain.errors import ErrorCode, PageHandError


def test_auth_epoch_guard_named_conflict_and_forget() -> None:
    guard = AuthEpochGuard()
    with pytest.raises(PageHandError) as stale:
        guard.assert_blob("p1", current_epoch=1, blob_epoch=0)
    assert stale.value.code is ErrorCode.AUTH_STALE
    with pytest.raises(PageHandError) as conflict:
        guard.assert_blob("p1", current_epoch=1, blob_epoch=0)
    assert conflict.value.code is ErrorCode.AUTH_CONFLICT

    guard.forget("p1")
    assert guard._stale_seen == set()  # noqa: SLF001 - guard internals under test
    with pytest.raises(PageHandError) as fresh:
        guard.assert_blob("p1", current_epoch=1, blob_epoch=0)
    assert fresh.value.code is ErrorCode.AUTH_STALE
