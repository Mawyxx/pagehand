"""M2-FIX5 — action fields are validated before any claim (ADR 0041)."""

from __future__ import annotations

import base64

import pytest

from pagehand.domain.actions import ActionType, parse_action, parse_batch
from pagehand.domain.bounds import Bounds
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.events import EventCursor


def _click(**extra: object) -> dict[str, object]:
    return {"type": "click", "element_id": "el_0", **extra}


@pytest.mark.parametrize("value", ["bogus", "networkidle", "response=303"])
def test_unsupported_wait_for_is_invalid(value: str) -> None:
    with pytest.raises(PageHandError) as error:
        parse_action(_click(wait_for=value))
    assert error.value.code is ErrorCode.TOOL_ACTION_INVALID


@pytest.mark.parametrize("value", [123, True, ["navigation"]])
def test_non_string_wait_for_is_invalid(value: object) -> None:
    with pytest.raises(PageHandError) as error:
        parse_action(_click(wait_for=value))
    assert error.value.code is ErrorCode.TOOL_ACTION_INVALID


def test_wait_for_ms_budget_is_a_limit() -> None:
    with pytest.raises(PageHandError) as error:
        parse_action(_click(wait_for="ms=999999"), bounds=Bounds())
    assert error.value.code is ErrorCode.LIMIT_EXCEEDED


@pytest.mark.parametrize("value", ["ms=x", "ms=-1", "selector=", "ready=forever"])
def test_malformed_wait_conditions_are_invalid(value: str) -> None:
    with pytest.raises(PageHandError) as error:
        parse_action(_click(wait_for=value))
    assert error.value.code is ErrorCode.TOOL_ACTION_INVALID


@pytest.mark.parametrize("value", ["none", "navigation", "network_idle", "mutation", "ms=5"])
def test_supported_click_waits_parse(value: str) -> None:
    assert parse_action(_click(wait_for=value)).wait_for == value


def test_wait_action_accepts_only_wait_conditions() -> None:
    with pytest.raises(PageHandError) as error:
        parse_action({"type": "wait", "wait_for": "navigation"})
    assert error.value.code is ErrorCode.TOOL_ACTION_INVALID
    assert parse_action({"type": "wait", "wait_for": "ready=load"}).wait_for == "ready=load"


def test_wait_for_on_a_non_waiting_action_is_rejected() -> None:
    with pytest.raises(PageHandError) as error:
        parse_action({"type": "scroll", "delta_y": 10, "wait_for": "mutation"})
    assert error.value.code is ErrorCode.TOOL_ACTION_INVALID


@pytest.mark.parametrize(
    "action",
    (
        {"type": "navigate", "url": 123},
        {"type": "click", "element_id": "el_0", "wait_for": 123},
        {"type": "fill", "element_id": "el_0", "value": 123},
        {"type": "press", "key": 123},
        {"type": "upload", "element_id": "el_0", "file_ref": 123},
        {"type": "click", "element_id": 123},
        {"type": "click", "element_id": "el_0", "snapshot_id": 7},
        {"type": "click", "element_id": "el_0", "values": [1, 2]},
        {"type": "click", "element_id": "el_0", "values": "not-a-list"},
    ),
)
def test_string_fields_are_type_checked(action: dict[str, object]) -> None:
    with pytest.raises(PageHandError) as error:
        parse_action(action)
    assert error.value.code is ErrorCode.TOOL_ACTION_INVALID


@pytest.mark.parametrize(
    "action",
    (
        {"type": "navigate", "url": "https://example.com/" + "a" * 9000},
        {"type": "click", "element_id": "el_" + "a" * 200},
        {"type": "press", "key": "K" * 100},
        {"type": "click", "element_id": "el_0", "values": ["v" * 100_001]},
        {"type": "click", "element_id": "el_0", "values": ["v"] * 1_001},
    ),
)
def test_string_fields_are_length_bounded(action: dict[str, object]) -> None:
    with pytest.raises(PageHandError) as error:
        parse_action(action)
    assert error.value.code is ErrorCode.LIMIT_EXCEEDED


@pytest.mark.parametrize("element_id", ["el 0", "el/0", "el\n0"])
def test_element_id_allowlist(element_id: str) -> None:
    with pytest.raises(PageHandError) as error:
        parse_action({"type": "click", "element_id": element_id})
    assert error.value.code is ErrorCode.TOOL_ACTION_INVALID


def test_valid_fields_round_trip() -> None:
    spec = parse_action(
        {
            "type": "click",
            "element_id": "el_0",
            "snapshot_id": "snap_1",
            "ref": 2,
            "wait_for": "selector=.ready",
            "timeout_ms": 5_000,
            "values": ["a", "b"],
        }
    )
    assert spec.type is ActionType.CLICK
    assert spec.snapshot_id == "snap_1"
    assert spec.values == ("a", "b")


def test_batch_limit_still_reported() -> None:
    with pytest.raises(PageHandError) as error:
        parse_batch([_click()] * 3, max_actions=2)
    assert error.value.code is ErrorCode.LIMIT_EXCEEDED


def test_event_cursor_rejects_non_string_and_oversized_values() -> None:
    with pytest.raises(PageHandError) as non_string:
        EventCursor.decode(123)  # type: ignore[arg-type]
    assert non_string.value.code is ErrorCode.CURSOR_INVALID
    with pytest.raises(PageHandError) as oversized:
        EventCursor.decode("A" * 8_192)
    assert oversized.value.code is ErrorCode.CURSOR_INVALID


def test_event_cursor_round_trip() -> None:
    assert EventCursor.decode(EventCursor(7).encode()).seq == 7
    with pytest.raises(PageHandError):
        EventCursor.decode(base64.urlsafe_b64encode(b'{"s":-1}').decode())


@pytest.mark.parametrize(
    "action",
    (
        {"type": "click", "element_id": "el_0", "wait_for": "   "},
        {"type": "wait", "wait_for": "selector="},
        {"type": "wait", "wait_for": "bogus"},
        {"type": "click"},
        {"type": 1},
    ),
)
def test_pre_claim_validation_edges(action: dict[str, object]) -> None:
    with pytest.raises(PageHandError) as error:
        parse_action(action)
    assert error.value.code is ErrorCode.TOOL_ACTION_INVALID


def test_wait_action_ms_and_literal_conditions() -> None:
    assert parse_action({"type": "wait", "wait_for": "ms=5"}).wait_for == "ms=5"
    assert parse_action({"type": "wait", "wait_for": "network_idle"}).wait_for == "network_idle"
    assert (
        parse_action({"type": "wait", "wait_for": "selector=.ready"}).wait_for == "selector=.ready"
    )
    with pytest.raises(PageHandError) as error:
        parse_action({"type": "wait", "wait_for": "ready=forever"})
    assert error.value.code is ErrorCode.TOOL_ACTION_INVALID
    assert parse_action({"type": "wait", "ms": 5}).ms == 5


@pytest.mark.parametrize("batch", ([], "not-a-list", None))
def test_batch_shape_validation(batch: object) -> None:
    with pytest.raises(PageHandError) as error:
        parse_batch(batch)
    assert error.value.code is ErrorCode.TOOL_ACTION_INVALID


def test_batch_items_must_be_objects() -> None:
    with pytest.raises(PageHandError) as error:
        parse_batch([1])
    assert error.value.code is ErrorCode.TOOL_ACTION_INVALID
