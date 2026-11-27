"""T-400…T-403, T-405 — autonomy: no human bootstrap, explicit fallback."""

from __future__ import annotations

from pagehand.composition import build_app
from pagehand.config import Autonomy, Config
from pagehand.domain.errors import ErrorCode
from pagehand.domain.model import Attributes, Element, ElementState, TextBlock
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


async def _app(autonomy: Autonomy, page: FakePage | None = None):
    clock = FakeClock()
    return await build_app(
        Config(real_io=False, autonomy=autonomy),
        driver=FakeBrowserDriver(page or FakePage()),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def test_full_mode_opens_without_human() -> None:
    app = await _app(Autonomy.FULL)
    try:
        result = await app.tools.dispatch("page_session", {"action": "open"})
        assert result.ok is True
        assert result.data is not None
    finally:
        await app.close()


async def test_full_mode_handoff_is_disabled() -> None:
    app = await _app(Autonomy.FULL)
    try:
        session = await app.tools.dispatch("page_session", {"action": "open"})
        assert session.data is not None
        session_id = str(session.data["session"]["session_id"])
        handoff = await app.tools.dispatch(
            "page_handoff", {"action": "request", "session_id": session_id}
        )
        assert handoff.error is not None
        assert handoff.error["code"] == ErrorCode.HANDOFF_DISABLED
    finally:
        await app.close()


async def test_assisted_mode_handoff_is_explicit_not_hang() -> None:
    app = await _app(Autonomy.ASSISTED)
    try:
        session = await app.tools.dispatch("page_session", {"action": "open"})
        assert session.data is not None
        session_id = str(session.data["session"]["session_id"])
        handoff = await app.tools.dispatch(
            "page_handoff", {"action": "request", "session_id": session_id, "wait": False}
        )
        assert handoff.ok is True, handoff.error
        assert handoff.data is not None
        assert handoff.data["state"] == "waiting_human"
        assert handoff.data["console_url"].startswith("http://127.0.0.1:")
        cancelled = await app.tools.dispatch(
            "page_handoff", {"action": "cancel", "handoff_id": handoff.data["handoff_id"]}
        )
        assert cancelled.ok is True
        assert cancelled.data is not None
        assert cancelled.data["cancelled"] is True
    finally:
        await app.close()


async def test_full_mode_captcha_returns_auth_required_without_hang() -> None:
    button = Element(
        id="el_continue",
        ref=1,
        kind="button",
        role="button",
        tag="button",
        name="Continue",
        text="Continue",
        state=ElementState(),
        attributes=Attributes(type="button"),
        selector="#continue",
    )
    page = FakePage(
        elements=(button,),
        text_blocks=(
            TextBlock(
                id="tx_0",
                kind="paragraph",
                tag="p",
                text="Please complete the CAPTCHA to continue",
            ),
        ),
    )
    app = await _app(Autonomy.FULL, page)
    try:
        session = await app.tools.dispatch("page_session", {"action": "open"})
        assert session.data is not None
        session_id = str(session.data["session"]["session_id"])
        result = await app.tools.dispatch(
            "page_invoke", {"session_id": session_id, "element_id": "el_continue"}
        )
        assert result.ok is False
        assert result.error is not None
        assert result.error["code"] == ErrorCode.AUTH_REQUIRED
        assert result.error["retryable"] is False
        assert page.actions == []
    finally:
        await app.close()
