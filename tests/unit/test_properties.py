"""Property tests for deterministic identity, cursors and redaction."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from pagehand.domain.bounds import Cursor
from pagehand.domain.identity import ElementDescriptor, element_id
from pagehand.domain.redact import redact_url


@given(st.text(min_size=1, max_size=40), st.text(min_size=1, max_size=40))
def test_element_id_is_deterministic_for_any_anchor(left: str, right: str) -> None:
    first = ElementDescriptor(tag="button", anchor_kind="id", anchor_value=left)
    second = ElementDescriptor(tag="button", anchor_kind="id", anchor_value=right)
    assert element_id(first) == element_id(first)
    if left != right:
        assert element_id(first) != element_id(second)


@given(
    st.text(min_size=1, max_size=20),
    st.integers(min_value=0, max_value=10_000),
    st.integers(min_value=0, max_value=10_000),
)
def test_cursor_roundtrip(revision: str, block: int, offset: int) -> None:
    cursor = Cursor(page_revision=revision, block_index=block, char_offset=offset)
    assert Cursor.decode(cursor.encode()) == cursor


@given(st.text(max_size=80))
def test_redact_url_is_idempotent(value: str) -> None:
    url = f"https://example.com/path?q={value}"
    assert redact_url(redact_url(url)) == redact_url(url)
