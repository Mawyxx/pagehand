"""T-250…T-253, T-376 — read modes: observe, find, outline, ax, events."""

from __future__ import annotations

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode
from pagehand.domain.model import (
    Attributes,
    ConsoleSummary,
    Element,
    ElementState,
    Form,
    TextBlock,
)
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


def _button(element_id: str, name: str, ref: int) -> Element:
    return Element(
        id=element_id,
        ref=ref,
        kind="button",
        role="button",
        tag="button",
        name=name,
        text=name,
        state=ElementState(),
        attributes=Attributes(),
    )


def _page() -> FakePage:
    return FakePage(
        url="https://example.com/register",
        title="Register",
        elements=(
            _button("el_signin", "Sign in", 1),
            _button("el_signup", "Sign up", 2),
            _button("el_delete", "Delete account", 3),
            Element(
                id="el_nav",
                ref=4,
                kind="navigation",
                role="navigation",
                tag="nav",
                name="Main",
                text="Main",
                state=ElementState(),
                attributes=Attributes(),
            ),
        ),
        forms=(Form(id="f_1", name="Login", action="/login", method="POST", enctype=""),),
        text_blocks=(
            TextBlock(id="tx_h1", kind="heading", tag="h1", text="Create account", level=1),
            TextBlock(id="tx_h2a", kind="heading", tag="h2", text="Details", level=2),
            TextBlock(id="tx_h2b", kind="heading", tag="h2", text="Security", level=2),
            TextBlock(id="tx_p", kind="paragraph", tag="p", text="Free for 14 days"),
        ),
        console=ConsoleSummary(errors=0, warnings=1),
    )


async def _app(page: FakePage) -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def test_observe_returns_one_call_situation() -> None:
    """T-250: the default read carries the whole decision context."""
    app = await _app(_page())
    try:
        session_id = await _open(app)
        read = await app.tools.dispatch("page_read", {"session_id": session_id})
        assert read.ok is True and read.data is not None
        data = read.data
        for key in (
            "page_revision",
            "snapshot_id",
            "navigation",
            "forms",
            "key_elements",
            "text_summary",
            "counts",
            "console",
            "suggested_actions",
        ):
            assert key in data, key
        assert data["forms"][0]["id"] == "f_1"
        assert data["text_summary"].startswith("heading: Create account")
        assert data["page"]["text"]["blocks"] == []
        assert data["console"] == {"errors": 0, "warnings": 1}
        assert data["context_chars"] <= data["context_budget"] == 4096
    finally:
        await app.close()


async def test_find_returns_only_matching_ids_and_honors_limit() -> None:
    """T-251: role=button name~Sign limit=1 returns one precise descriptor."""
    app = await _app(_page())
    try:
        session_id = await _open(app)
        found = await app.tools.dispatch(
            "page_read",
            {
                "mode": "find",
                "session_id": session_id,
                "query": "role=button name~Sign limit=1",
            },
        )
        assert found.ok is True and found.data is not None
        data = found.data
        assert data["count"] == 1
        assert data["total_matches"] == 2
        assert data["limit"] == 1
        assert [item["id"] for item in data["results"]] == ["el_signin"]
        assert all(item["role"] == "button" for item in data["results"])
    finally:
        await app.close()


async def test_find_rejects_bad_grammar() -> None:
    app = await _app(_page())
    try:
        session_id = await _open(app)
        bad = await app.tools.dispatch(
            "page_read",
            {"mode": "find", "session_id": session_id, "query": "bogus field"},
        )
        assert bad.ok is False and bad.error is not None
        assert bad.error["code"] == ErrorCode.TOOL_ACTION_INVALID
        too_large = await app.tools.dispatch(
            "page_read",
            {"mode": "find", "session_id": session_id, "query": "limit=999"},
        )
        assert too_large.ok is False and too_large.error is not None
        assert too_large.error["code"] == ErrorCode.LIMIT_EXCEEDED
    finally:
        await app.close()


async def test_outline_has_headings_landmarks_forms_and_bounded_depth() -> None:
    """T-252: compact tree with stable ids; depth never exceeds max_depth."""
    app = await _app(_page())
    try:
        session_id = await _open(app)
        outline = await app.tools.dispatch(
            "page_read",
            {"mode": "outline", "session_id": session_id, "max_depth": 2},
        )
        assert outline.ok is True and outline.data is not None
        data = outline.data
        assert data["max_depth"] == 2
        ids = _ids(data["nodes"])
        assert "tx_h1" in ids and "el_nav" in ids and "f_1" in ids
        kinds = {node["kind"] for node in _flatten(data["nodes"])}
        assert {"heading", "landmark", "form"} <= kinds
        depths = [node["depth"] for node in _flatten(data["nodes"])]
        assert max(depths) <= 2
        assert data["node_count"] <= 200
    finally:
        await app.close()


async def test_ax_unavailable_is_explicit() -> None:
    """T-253: no engine signal means an explicit reason, not fake nodes."""
    app = await _app(_page())
    try:
        session_id = await _open(app)
        ax = await app.tools.dispatch("page_read", {"mode": "ax", "session_id": session_id})
        assert ax.ok is True and ax.data is not None
        assert ax.data["available"] is False
        assert ax.data["nodes"] == []
        assert ax.data["unavailable_reason"]
    finally:
        await app.close()


async def test_ax_is_bounded_when_the_engine_provides_a_tree() -> None:
    class AxPage(FakePage):
        async def accessibility_snapshot(self) -> list[dict[str, object]]:
            return [
                {
                    "role": "main",
                    "name": "Main",
                    "children": [
                        {"role": "button", "name": "One"},
                        {"role": "button", "name": "Two"},
                        {"role": "textbox", "name": "Email"},
                    ],
                }
            ]

    app = await _app(AxPage())
    try:
        session_id = await _open(app)
        ax = await app.tools.dispatch(
            "page_read",
            {"mode": "ax", "session_id": session_id, "max_nodes": 3},
        )
        assert ax.ok is True and ax.data is not None
        data = ax.data
        assert data["available"] is True
        assert data["node_count"] == 3
        assert data["nodes"][0]["role"] == "main"
        assert data["nodes"][0]["name"] == "Main"
        assert data["truncated"] is True
        assert all(node["role"] for node in data["nodes"])
    finally:
        await app.close()


async def test_events_pull_is_bounded_and_cursor_is_validated() -> None:
    page = _page()
    app = await _app(page)
    try:
        session_id = await _open(app)
        await app.tools.dispatch(
            "page_nav",
            {"action": "goto", "session_id": session_id, "url": "https://example.com/x"},
        )
        await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "press", "key": "Tab"}]},
        )
        first = await app.tools.dispatch(
            "page_read", {"mode": "events", "session_id": session_id, "limit": 1}
        )
        assert first.ok is True and first.data is not None
        assert len(first.data["events"]) == 1
        cursor = first.data["next_cursor"]
        assert isinstance(cursor, str)
        following = await app.tools.dispatch(
            "page_read",
            {"mode": "events", "session_id": session_id, "cursor": cursor, "limit": 2},
        )
        assert following.ok is True and following.data is not None
        assert all(
            event["seq"] > first.data["events"][0]["seq"] for event in following.data["events"]
        )
        too_many = await app.tools.dispatch(
            "page_read", {"mode": "events", "session_id": session_id, "limit": 201}
        )
        assert too_many.ok is False and too_many.error is not None
        assert too_many.error["code"] == ErrorCode.LIMIT_EXCEEDED
        broken = await app.tools.dispatch(
            "page_read", {"mode": "events", "session_id": session_id, "cursor": "%%%"}
        )
        assert broken.ok is False and broken.error is not None
        assert broken.error["code"] == ErrorCode.CURSOR_INVALID
    finally:
        await app.close()


async def test_unknown_read_mode_is_rejected_with_allowed_values() -> None:
    """T-376: fail closed, never silently default to observe."""
    app = await _app(_page())
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch("page_read", {"mode": "bogus", "session_id": session_id})
        assert result.ok is False and result.error is not None
        assert result.error["code"] == ErrorCode.TOOL_ACTION_INVALID
        allowed = result.error["details"]["allowed"]
        assert {"observe", "snapshot", "find", "outline", "ax", "events"} <= set(allowed)
    finally:
        await app.close()


def _flatten(nodes: list[dict[str, object]]) -> list[dict[str, object]]:
    result: list[dict[str, object]] = []
    for node in nodes:
        result.append(node)
        children = node.get("children")
        if isinstance(children, list):
            result.extend(_flatten(children))
    return result


def _ids(nodes: list[dict[str, object]]) -> set[str]:
    return {str(node["id"]) for node in _flatten(nodes)}
