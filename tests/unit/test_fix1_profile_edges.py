"""M3-FIX1 — profile lifecycle edge: rotation requires created."""

from __future__ import annotations

import pytest

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.profile import Lifecycle, Profile


def test_rotate_auth_is_created_only() -> None:
    deleted = Profile("p_1", "work", Lifecycle.DELETED, 1, 1)
    with pytest.raises(PageHandError) as exc:
        deleted.rotate_auth(2)
    assert exc.value.code is ErrorCode.PROFILE_ARCHIVED
