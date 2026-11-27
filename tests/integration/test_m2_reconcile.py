"""M2 integration — dispatch reconciliation is read-only and never re-dispatches."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pagehand.application.dispatch import digest_payload
from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode
from pagehand.domain.model import Attributes, Element, ElementState
from pagehand.ports.browser import Navigation
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


def _button() -> Element:
    return Element(
        id="el_go",
        ref=1,
        kind="button",
        role="button",
        tag="button",
        name="Go",
        text="Go",
        state=ElementState(),
        attributes=Attributes(),
        selector="#go",
    )


def _link() -> Element:
    return Element(
        id="el_next",
        ref=2,
        kind="link",
        role="link",
        tag="a",
        name="Next",
        text="Next",
        state=ElementState(),
        attributes=Attributes(href="https://example.com/next"),
        selector="#next",
    )


async def _app(page: FakePage, root: Path) -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False, artifact_root=root),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "rec"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def _invoke(app: App, session: str, element_id: str) -> Any:
    return await app.tools.dispatch(
        "page_invoke",
        {"session_id": session, "element_id": element_id, "observe": "compact"},
    )


async def _reconcile(app: App, session_id: str, dispatch_id: str) -> Any:
    return await app.tools.dispatch(
        "page_reconcile", {"session_id": session_id, "dispatch_id": dispatch_id}
    )


async def test_successful_dispatch_reconciles_as_applied(tmp_path: Path) -> None:
    page = FakePage(url="https://example.com/", elements=(_link(),))
    app = await _app(page, tmp_path)
    try:
        session = await _open(app)
        result = await _invoke(app, session, "el_next")
        assert result.ok is True, result.error
        dispatch_id = result.data["dispatch_id"]
        reconciled = await _reconcile(app, session, dispatch_id)
        assert reconciled.ok is True, reconciled.error
        assert reconciled.data["outcome"] == "applied"
        assert reconciled.data["redispatched"] is False
        assert reconciled.data["evidence"]["outcome"] == "ok"
    finally:
        await app.close()


async def test_t377_post_dispatch_timeout_is_unknown_not_retryable(tmp_path: Path) -> None:
    page = _CountPage(url="https://example.com/", elements=(_button(),))
    page.click_failures = 1
    app = await _app(page, tmp_path)
    try:
        session = await _open(app)
        result = await _invoke(app, session, "el_go")
        assert result.ok is False
        assert result.error is not None
        assert result.error["code"] == ErrorCode.ACTION_OUTCOME_UNKNOWN
        details = result.error["details"]
        assert details["dispatched"] is True
        assert details["safe_to_retry_action"] is False
        assert str(details["dispatch_id"]).startswith("d_")
        assert page.attempts == 1
        reconciled = await _reconcile(app, session, details["dispatch_id"])
        assert reconciled.data["outcome"] == "unknown"
        assert reconciled.data["redispatched"] is False
        assert reconciled.data["evidence"]["ledger_state"] == "committed"
        assert page.attempts == 1
    finally:
        await app.close()


async def test_t378_batch_normalizes_post_dispatch_failure(tmp_path: Path) -> None:
    page = _CountPage(url="https://example.com/", elements=(_button(),))
    page.click_failures = 1
    app = await _app(page, tmp_path)
    try:
        session = await _open(app)
        result = await app.tools.dispatch(
            "page_act",
            {"session_id": session, "actions": [{"type": "click", "element_id": "el_go"}]},
        )
        assert result.ok is True, result.error
        data = result.data
        assert data["partial"] is True
        assert data["dispatched"] is True
        assert data["safe_to_retry_action"] is False
        assert data["dispatch_id"].startswith("d_")
        entry = data["results"][0]
        assert entry["status"] == "error"
        assert entry["code"] == ErrorCode.ACTION_TIMEOUT
        assert entry["outcome_unknown"] is True
        assert page.attempts == 1
        reconciled = await _reconcile(app, session, data["dispatch_id"])
        assert reconciled.data["outcome"] == "unknown"
        assert page.attempts == 1
    finally:
        await app.close()


async def test_unexpected_post_dispatch_crash_is_unknown(tmp_path: Path) -> None:
    page = _BoomPage(url="https://example.com/", elements=(_button(),))
    app = await _app(page, tmp_path)
    try:
        session = await _open(app)
        result = await _invoke(app, session, "el_go")
        assert result.ok is False
        assert result.error["code"] == ErrorCode.ACTION_OUTCOME_UNKNOWN
        assert result.error["details"]["dispatched"] is True
        assert result.error["details"]["safe_to_retry_action"] is False
        assert result.error["details"]["code"] == ErrorCode.INTERNAL_ERROR
        assert str(result.error["details"]["dispatch_id"]).startswith("d_")
    finally:
        await app.close()


async def test_claimed_but_never_dispatched_reconciles_not_applied(tmp_path: Path) -> None:
    page = _CountPage(url="https://example.com/", elements=(_button(),))
    app = await _app(page, tmp_path)
    try:
        session = await _open(app)
        claim = app.dispatch.claim(
            "manual:1",
            digest_payload({"intent": "never-sent"}),
            session_id=session,
        )
        reconciled = await _reconcile(app, session, claim.record.dispatch_id)
        assert reconciled.data["outcome"] == "not_applied"
        assert reconciled.data["redispatched"] is False
        assert page.attempts == 0
    finally:
        await app.close()


async def test_unknown_dispatch_id_is_honest(tmp_path: Path) -> None:
    app = await _app(FakePage(), tmp_path)
    try:
        session = await _open(app)
        reconciled = await _reconcile(app, session, "d_absent")
        assert reconciled.data["outcome"] == "unknown"
        assert reconciled.data["evidence"] == {"reason": "dispatch_not_found"}
        assert reconciled.data["redispatched"] is False
    finally:
        await app.close()


class _BoomPage(FakePage):
    async def click(
        self,
        selector: str,
        *,
        wait_for_navigation: bool = False,
        frame_id: str = "f0",
    ) -> None:
        raise RuntimeError("tab crashed")


class _CountPage(FakePage):
    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.attempts = 0

    async def click(
        self,
        selector: str,
        *,
        wait_for_navigation: bool = False,
        frame_id: str = "f0",
    ) -> Navigation | None:
        self.attempts += 1
        return await super().click(
            selector,
            wait_for_navigation=wait_for_navigation,
            frame_id=frame_id,
        )
