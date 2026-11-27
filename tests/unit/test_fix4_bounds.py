"""M2-FIX4 — cursor decoding is strict: exact ints, bounded, named error (A42)."""

from __future__ import annotations

import base64
import json

import pytest

from pagehand.domain.bounds import Cursor
from pagehand.domain.errors import ErrorCode, PageHandError


def _encoded(payload: object) -> str:
    return base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()


def _raw(json_text: str) -> str:
    return base64.urlsafe_b64encode(json_text.encode()).decode()


def _invalid(value: str) -> None:
    with pytest.raises(PageHandError) as raised:
        Cursor.decode(value)
    assert raised.value.code is ErrorCode.CURSOR_INVALID


@pytest.mark.parametrize(
    "value",
    (
        _encoded({"r": "rev_1", "b": -0.5, "c": 0}),
        _encoded({"r": "rev_1", "b": True, "c": 0}),
        _encoded({"r": "rev_1", "b": "3", "c": 0}),
        _raw('{"r":"rev_1","b":1e309,"c":0}'),
        _encoded({"r": "rev_1", "b": -1, "c": 0}),
        _encoded({"r": "rev_1", "b": 1_000_000_000, "c": 0}),
        _encoded({"r": "rev_1", "b": 0, "c": -1}),
        _encoded({"r": 7, "b": 0, "c": 0}),
        _encoded({"b": 0, "c": 0}),
        _encoded([]),
        "!!!not-base64!!!",
        "",
        "A" * 5_000,
    ),
)
def test_malformed_and_out_of_range_cursors_are_named(value: str) -> None:
    _invalid(value)


def test_valid_cursor_round_trips() -> None:
    cursor = Cursor(page_revision="rev_1", block_index=2, char_offset=7)
    decoded = Cursor.decode(cursor.encode())
    assert decoded == cursor


@pytest.mark.parametrize("name", ("timeout_ms", "ms", "delta_y"))
@pytest.mark.parametrize("value", (True, 1.5, "3"))
def test_action_numbers_reject_wrong_types(name: str, value: object) -> None:
    from pagehand.domain.actions import parse_action

    with pytest.raises(PageHandError) as raised:
        parse_action({"type": "scroll", name: value})
    assert raised.value.code is ErrorCode.TOOL_ACTION_INVALID


@pytest.mark.parametrize(
    ("name", "value"),
    (
        ("timeout_ms", 0),
        ("timeout_ms", 10_000_000),
        ("ms", -1),
        ("ms", 10_000_000),
        ("delta_y", 2_000_000),
    ),
)
def test_action_numbers_reject_out_of_range(name: str, value: int) -> None:
    from pagehand.domain.actions import parse_action

    with pytest.raises(PageHandError) as raised:
        parse_action({"type": "scroll", name: value})
    assert raised.value.code is ErrorCode.LIMIT_EXCEEDED


def test_action_number_bounds_accept_edges() -> None:
    from pagehand.domain.actions import parse_action

    spec = parse_action({"type": "scroll", "timeout_ms": 1, "ms": 0, "delta_y": -1_000_000})
    assert spec.timeout_ms == 1
    assert spec.ms == 0
    assert spec.delta_y == -1_000_000
