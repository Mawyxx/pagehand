"""T-107 / T-108 — wait primitive and navigation actions."""

from __future__ import annotations

from pagehand.composition import App
from pagehand.domain.errors import ErrorCode


async def _open(app: App) -> str:
    result = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "p2"})
    assert result.data is not None
    return str(result.data["session"]["session_id"])


async def test_nav_reload_back_forward(app: App) -> None:
    session_id = await _open(app)
    for action in ("reload", "back", "forward"):
        result = await app.tools.dispatch("page_nav", {"action": action, "session_id": session_id})
        assert result.ok is True


async def test_wait_text_url_network_mutation_ms_ready(app: App) -> None:
    session_id = await _open(app)
    conditions = [
        "text=Welcome",
        "url=/next",
        "network_idle",
        "mutation",
        "ms=10",
        "ready=complete",
    ]
    for condition in conditions:
        result = await app.tools.dispatch(
            "page_wait_for", {"session_id": session_id, "condition": condition}
        )
        assert result.ok is True, condition


async def test_wait_unknown_condition_is_tool_action_invalid(app: App) -> None:
    session_id = await _open(app)
    result = await app.tools.dispatch(
        "page_wait_for", {"session_id": session_id, "condition": "bogus"}
    )
    assert result.ok is False
    assert result.error is not None
    assert result.error["code"] == ErrorCode.TOOL_ACTION_INVALID
