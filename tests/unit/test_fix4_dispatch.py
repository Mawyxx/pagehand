"""M2-FIX4 — pre-dispatch boundary errors never claim or mark unknown (A14)."""

from __future__ import annotations

from pathlib import Path

import pytest

from pagehand.application.dispatch import PRE_DISPATCH
from pagehand.composition import App, build_app
from pagehand.config import Autonomy, Config
from pagehand.domain.errors import ErrorCode
from pagehand.domain.model import Attributes, Element, ElementState
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


def _element() -> Element:
    return Element(
        id="el_0",
        ref=1,
        kind="button",
        role="button",
        tag="button",
        name="Go",
        text="Go",
        state=ElementState(),
        attributes=Attributes(),
        selector="#el_0",
    )


async def _app(tmp_path: Path) -> tuple[App, FakePage]:
    page = FakePage(url="https://example.com/", elements=(_element(),))
    clock = FakeClock()
    upload = tmp_path / "u"
    upload.mkdir(parents=True, exist_ok=True)
    return (
        await build_app(
            Config(
                real_io=False,
                autonomy=Autonomy.FULL,
                artifact_root=tmp_path / "a",
                upload_root=upload,
            ),
            driver=FakeBrowserDriver(page),
            extractor=FakeExtractor(),
            clock=clock,
            sleeper=FakeSleeper(clock),
        ),
        page,
    )


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "p"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


def _entry(result: object) -> dict[str, object]:
    assert isinstance(result, dict)
    results = result.get("results")
    assert isinstance(results, list) and results
    entry = results[0]
    assert isinstance(entry, dict)
    return entry


@pytest.mark.parametrize(
    ("action", "code"),
    (
        ({"type": "upload", "element_id": "el_0", "file_ref": "../escape.txt"}, "POLICY_BLOCKED"),
        ({"type": "navigate", "url": "file:///etc/passwd"}, "POLICY_BLOCKED"),
    ),
)
async def test_blocked_actions_are_pre_dispatch_and_release_the_claim(
    tmp_path: Path, action: dict[str, object], code: str
) -> None:
    app, page = await _app(tmp_path)
    try:
        session = await _open(app)
        acted = await app.tools.dispatch("page_act", {"session_id": session, "actions": [action]})
        assert acted.ok is True, acted.error
        assert acted.data is not None
        entry = _entry(acted.data)
        assert entry["code"] == code
        assert entry["dispatched"] is False
        assert entry["outcome_unknown"] is False
        assert acted.data["dispatched"] is False
        assert acted.data["safe_to_retry_action"] is True
        assert page.actions == []
        assert app.dispatch.pending() == 0
    finally:
        await app.close()


async def test_wrong_timeout_type_is_invalid_before_claim(tmp_path: Path) -> None:
    app, page = await _app(tmp_path)
    try:
        session = await _open(app)
        acted = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session,
                "actions": [{"type": "click", "element_id": "el_0", "timeout_ms": "soon"}],
            },
        )
        assert acted.ok is False
        assert acted.error is not None
        assert acted.error["code"] == ErrorCode.TOOL_ACTION_INVALID
        assert page.actions == []
        assert app.dispatch.pending() == 0
    finally:
        await app.close()


async def test_out_of_range_timeout_is_a_limit_error_before_claim(tmp_path: Path) -> None:
    app, page = await _app(tmp_path)
    try:
        session = await _open(app)
        acted = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session,
                "actions": [{"type": "click", "element_id": "el_0", "timeout_ms": 10_000_000}],
            },
        )
        assert acted.ok is False
        assert acted.error is not None
        assert acted.error["code"] == ErrorCode.LIMIT_EXCEEDED
        assert page.actions == []
        assert app.dispatch.pending() == 0
    finally:
        await app.close()


def test_boundary_validation_codes_are_pre_dispatch() -> None:
    for code in (
        ErrorCode.POLICY_BLOCKED,
        ErrorCode.LIMIT_EXCEEDED,
        ErrorCode.TOOL_ACTION_INVALID,
        ErrorCode.ELEMENT_AMBIGUOUS,
        ErrorCode.TARGET_MISMATCH,
        ErrorCode.FRAME_UNAVAILABLE,
    ):
        assert code in PRE_DISPATCH
