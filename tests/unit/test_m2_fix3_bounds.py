"""M2-FIX3 — bounds: ms= waits, batch/resume size, cursor ranges (A42)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.actions import parse_batch
from pagehand.domain.bounds import Cursor
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Attributes, Element, ElementState, TextBlock
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


def _element(index: int = 0) -> Element:
    return Element(
        id=f"el_{index}",
        ref=index + 1,
        kind="button",
        role="button",
        tag="button",
        name=f"Item {index}",
        text=f"Item {index}",
        state=ElementState(),
        attributes=Attributes(),
        selector=f"#el_{index}",
    )


def _texts() -> tuple[TextBlock, ...]:
    return (TextBlock(id="tx_a", kind="paragraph", tag="p", text="hello world"),)


async def _app(tmp_path: Path, page: FakePage) -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False, artifact_root=tmp_path / "a", upload_root=tmp_path / "u"),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def test_ms_wait_is_bounded_by_timeout_and_parsed(tmp_path: Path) -> None:
    app = await _app(tmp_path, FakePage())
    try:
        session = await _open(app)
        too_long = await app.tools.dispatch(
            "page_wait_for",
            {"session_id": session, "condition": "ms=999999", "timeout_ms": 1_000},
        )
        assert too_long.ok is False
        assert too_long.error is not None
        assert too_long.error["code"] == ErrorCode.LIMIT_EXCEEDED

        non_numeric = await app.tools.dispatch(
            "page_wait_for", {"session_id": session, "condition": "ms=abc"}
        )
        assert non_numeric.ok is False
        assert non_numeric.error is not None
        assert non_numeric.error["code"] == ErrorCode.TOOL_ACTION_INVALID

        negative = await app.tools.dispatch(
            "page_wait_for", {"session_id": session, "condition": "ms=-1"}
        )
        assert negative.ok is False
        assert negative.error is not None
        assert negative.error["code"] == ErrorCode.TOOL_ACTION_INVALID

        accepted = await app.tools.dispatch(
            "page_wait_for",
            {"session_id": session, "condition": "ms=10", "timeout_ms": 1_000},
        )
        assert accepted.ok is True, accepted.error
        assert accepted.data is not None
        assert accepted.data["matched"] is True
    finally:
        await app.close()


def test_parse_batch_enforces_max_actions_directly() -> None:
    with pytest.raises(PageHandError) as exc:
        parse_batch([{"type": "press", "key": "Tab"}] * 101, max_actions=100)
    assert exc.value.code is ErrorCode.LIMIT_EXCEEDED
    assert parse_batch([{"type": "press", "key": "Tab"}], max_actions=100)


async def test_act_batch_respects_max_actions(tmp_path: Path) -> None:
    app = await _app(tmp_path, FakePage(url="https://example.com/", elements=(_element(),)))
    try:
        session = await _open(app)
        actions = [{"type": "click", "element_id": "el_0"} for _ in range(101)]
        result = await app.tools.dispatch("page_act", {"session_id": session, "actions": actions})
        assert result.ok is False
        assert result.error is not None
        assert result.error["code"] == ErrorCode.LIMIT_EXCEEDED
    finally:
        await app.close()


async def test_task_resume_item_list_respects_max_actions(tmp_path: Path) -> None:
    app = await _app(tmp_path, FakePage(url="https://example.com/", elements=(_element(),)))
    try:
        session = await _open(app)
        started = await app.tools.dispatch(
            "page_task", {"action": "start", "goal": "g", "session_id": session}
        )
        assert started.data is not None
        task_id = str(started.data["task"]["task_id"])
        resumed = await app.tools.dispatch(
            "page_task",
            {
                "action": "resume",
                "task_id": task_id,
                "session_id": session,
                "items": [{"id": index} for index in range(101)],
            },
        )
        assert resumed.ok is False
        assert resumed.error is not None
        assert resumed.error["code"] == ErrorCode.LIMIT_EXCEEDED
    finally:
        await app.close()


async def test_cursor_rejects_negative_and_out_of_range_offsets(tmp_path: Path) -> None:
    original = base64.urlsafe_b64encode(json.dumps({"r": "rev", "b": -1, "c": 0}).encode()).decode()
    with pytest.raises(PageHandError) as exc:
        Cursor.decode(original)
    assert exc.value.code is ErrorCode.CURSOR_INVALID

    large_offset = base64.urlsafe_b64encode(
        json.dumps({"r": "rev", "b": 0, "c": 1_000_000_000}).encode()
    ).decode()
    # M2-FIX4 P1: decode itself bounds every offset; 1e9 is CURSOR_INVALID
    # immediately, not only when a page position happens to be smaller.
    with pytest.raises(PageHandError) as large:
        Cursor.decode(large_offset)
    assert large.value.code is ErrorCode.CURSOR_INVALID

    page = FakePage(url="https://example.com/text", elements=(_element(),), text_blocks=_texts())
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        observed = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session})
        assert observed.data is not None
        revision = str(observed.data["page_revision"])
        huge_char = Cursor(page_revision=revision, block_index=0, char_offset=10**9).encode()
        text = await app.tools.dispatch(
            "page_read", {"mode": "text", "session_id": session, "cursor": huge_char}
        )
        assert text.ok is False
        assert text.error is not None
        assert text.error["code"] == ErrorCode.CURSOR_INVALID

        huge_block = Cursor(page_revision=revision, block_index=10**6, char_offset=0).encode()
        snap = await app.tools.dispatch(
            "page_read", {"mode": "snapshot", "session_id": session, "cursor": huge_block}
        )
        assert snap.ok is False
        assert snap.error is not None
        assert snap.error["code"] == ErrorCode.CURSOR_INVALID

        invalid_b64 = await app.tools.dispatch(
            "page_read", {"mode": "text", "session_id": session, "cursor": "not-a-cursor"}
        )
        assert invalid_b64.ok is False
        assert invalid_b64.error is not None
        assert invalid_b64.error["code"] == ErrorCode.CURSOR_INVALID
    finally:
        await app.close()
