"""T-254/T-255 — runnable tool examples and actionable error hints."""

from __future__ import annotations

import json

from pagehand.composition import App
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.interfaces.mcp.contract import TOOLS, tools_for
from pagehand.interfaces.mcp.hints import apply_hint, hint_for

_MARKER = "Example: "


def _example(description: str) -> dict[str, object]:
    index = description.find(_MARKER)
    assert index >= 0, "every tool description carries an example"
    decoder = json.JSONDecoder()
    value, _ = decoder.raw_decode(description[index + len(_MARKER) :].strip())
    assert isinstance(value, dict)
    return value


def test_every_tool_description_has_a_runnable_json_example() -> None:
    """T-255: metadata is executable documentation, not prose."""
    assert len(tools_for("core")) == 16
    # M4 (T-898) + M5-D4 (T-1057) supersede the pre-network placeholder count;
    # every registered tool, including the network/capture owners, must still
    # carry a runnable example.
    assert len(TOOLS) == 24
    for name, description in TOOLS.items():
        assert len(description) <= 1024, f"{name} description exceeds 1 KB"
        example = _example(description)
        assert isinstance(example, dict), name


def test_page_act_example_covers_at_least_six_actions() -> None:
    example = _example(TOOLS["page_act"])
    actions = example["actions"]
    assert isinstance(actions, list) and len(actions) >= 6
    types = {action["type"] for action in actions if isinstance(action, dict)}
    assert {"fill", "select", "check", "press", "scroll", "click"} <= types
    assert all(isinstance(action.get("type"), str) for action in actions)


def test_page_read_example_names_a_real_mode() -> None:
    example = _example(TOOLS["page_read"])
    assert example["mode"] in {"observe", "snapshot", "text", "find", "outline", "ax", "events"}
    assert example["session_id"]


def test_every_named_error_has_a_non_empty_hint_and_closed_tool() -> None:
    """T-254: no named failure is a dead end."""
    for code in ErrorCode:
        hint, tool = hint_for(code)
        assert hint.strip(), code
        assert tool in TOOLS, f"{code} suggests unknown tool {tool}"


def test_apply_hint_preserves_the_original_failure() -> None:
    original = PageHandError(
        ErrorCode.ELEMENT_NOT_ACTIONABLE,
        "element is covered",
        details={"element_id": "el_1"},
        context={"url": "https://example.com"},
    )
    enriched = apply_hint(original)
    assert enriched.code is ErrorCode.ELEMENT_NOT_ACTIONABLE
    assert enriched.message == "element is covered"
    assert enriched.details == {"element_id": "el_1"}
    assert enriched.context == {"url": "https://example.com"}
    assert enriched.hint
    assert enriched.suggested_tool in TOOLS


async def test_provoked_invalid_mode_carries_hint_and_suggested_tool(app: App) -> None:
    opened = await app.tools.dispatch("page_session", {"action": "open"})
    assert opened.data is not None
    session_id = opened.data["session"]["session_id"]
    result = await app.tools.dispatch("page_read", {"mode": "bogus", "session_id": session_id})
    assert result.ok is False and result.error is not None
    assert result.error["code"] == ErrorCode.TOOL_ACTION_INVALID
    assert isinstance(result.error["hint"], str) and result.error["hint"].strip()
    assert result.error["suggested_tool"] in TOOLS
