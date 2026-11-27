"""T-080…T-082 bounds and cursors."""

from __future__ import annotations

import pytest

from pagehand.domain.bounds import Bounds, Cursor
from pagehand.domain.errors import ErrorCode, PageHandError


def test_check_range_rejects_out_of_bounds() -> None:
    with pytest.raises(PageHandError) as exc:
        Bounds().check_range("max_elements", 0, low=1, high=10)
    assert exc.value.code is ErrorCode.LIMIT_EXCEEDED
    assert exc.value.details["param"] == "max_elements"


def test_check_observe_rejects_too_many_elements() -> None:
    with pytest.raises(PageHandError):
        Bounds(max_elements=10).check_observe(11, 100)


def test_clamp_text_is_honest() -> None:
    clamped, truncated = Bounds(max_text_chars=5).clamp_text("abcdef")
    assert clamped == "abcde"
    assert truncated is True


def test_clamp_text_short_text_is_not_truncated() -> None:
    clamped, truncated = Bounds(max_text_chars=10).clamp_text("abc")
    assert clamped == "abc"
    assert truncated is False


def test_cursor_roundtrip() -> None:
    cursor = Cursor(page_revision="nav:1", block_index=2, char_offset=42)
    decoded = Cursor.decode(cursor.encode())
    assert decoded == cursor


def test_stale_cursor_is_rejected() -> None:
    cursor = Cursor(page_revision="nav:1")
    with pytest.raises(PageHandError) as exc:
        cursor.check_revision("nav:2")
    assert exc.value.code is ErrorCode.CURSOR_INVALID


def test_invalid_cursor_is_rejected() -> None:
    with pytest.raises(PageHandError) as exc:
        Cursor.decode("not-a-cursor")
    assert exc.value.code is ErrorCode.CURSOR_INVALID
