"""M2-FIX6 — ACTION-DSL parity: reserved/unknown fields fail before a claim.

Why: a documented `button: right` / `count` / `modifiers` that the engine silently
ignores turns a right-click request into a left click. The DSL contract is the
allowlist in `domain/action_fields.ACTION_KEYS`; everything else is rejected.
"""

from __future__ import annotations

import pytest

from pagehand.domain.actions import parse_action
from pagehand.domain.errors import ErrorCode, PageHandError


@pytest.mark.parametrize("field,value", [("button", "right"), ("count", 2), ("modifiers", ["Alt"])])
def test_unimplemented_click_options_are_rejected_not_silently_ignored(
    field: str, value: object
) -> None:
    with pytest.raises(PageHandError) as caught:
        parse_action({"type": "click", "element_id": "el_go", field: value})
    assert caught.value.code is ErrorCode.TOOL_ACTION_INVALID
    assert caught.value.details["param"] == field
    assert "not implemented in M2" in caught.value.message


@pytest.mark.parametrize("field", ["x", "delta_x", "to", "secret_ref", "prompt_text", "delay_ms"])
def test_reserved_fields_name_the_milestone(field: str) -> None:
    with pytest.raises(PageHandError) as caught:
        parse_action({"type": "scroll", "delta_y": 10, field: "v"})
    assert caught.value.code is ErrorCode.TOOL_ACTION_INVALID
    assert caught.value.details["param"] == field


def test_action_extract_points_at_the_owner_tool() -> None:
    with pytest.raises(PageHandError) as caught:
        parse_action({"type": "click", "element_id": "el_go", "extract": {"schema_name": "prices"}})
    assert caught.value.code is ErrorCode.TOOL_ACTION_INVALID
    assert caught.value.details["param"] == "extract"
    assert "page_extract(action=run)" in caught.value.message


def test_unknown_action_field_is_rejected() -> None:
    with pytest.raises(PageHandError) as caught:
        parse_action({"type": "click", "element_id": "el_go", "bogus": True})
    assert caught.value.code is ErrorCode.TOOL_ACTION_INVALID
    assert caught.value.details["param"] == "bogus"
    assert "type" in caught.value.details["allowed"]


def test_allowlisted_fields_still_parse() -> None:
    spec = parse_action(
        {
            "type": "click",
            "element_id": "el_go",
            "snapshot_id": "snap_1",
            "wait_for": "navigation",
            "timeout_ms": 5_000,
        }
    )
    assert spec.element_id == "el_go"
    assert spec.timeout_ms == 5_000
