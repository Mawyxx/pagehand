"""M2-FIX5 — explicit dispatch state for page_act (ADR 0041)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from pagehand.composition import App, build_app
from pagehand.config import Autonomy, Config
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import (
    Attributes,
    Bindings,
    Constraints,
    Element,
    ElementAction,
    ElementState,
    Field,
    Form,
    TextBlock,
)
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


async def _app(tmp_path: Path, page: FakePage) -> App:
    clock = FakeClock()
    return await build_app(
        Config(
            real_io=False,
            autonomy=Autonomy.FULL,
            artifact_root=tmp_path / "a",
            upload_root=tmp_path / "u",
        ),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "fix5"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


def _entry(data: dict[str, Any]) -> dict[str, Any]:
    results = data["results"]
    assert isinstance(results, list) and results
    entry = results[0]
    assert isinstance(entry, dict)
    return entry


@pytest.mark.parametrize(
    ("wait_for", "code"),
    (
        ("bogus", ErrorCode.TOOL_ACTION_INVALID),
        ("networkidle", ErrorCode.TOOL_ACTION_INVALID),
        ("response=303", ErrorCode.TOOL_ACTION_INVALID),
        (123, ErrorCode.TOOL_ACTION_INVALID),
        ("ms=999999", ErrorCode.LIMIT_EXCEEDED),
    ),
)
async def test_invalid_click_wait_for_never_clicks(
    tmp_path: Path, wait_for: object, code: ErrorCode
) -> None:
    page = FakePage(url="https://example.com/", elements=(_button(),))
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        acted = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session,
                "actions": [{"type": "click", "element_id": "el_go", "wait_for": wait_for}],
            },
        )
        assert acted.ok is False
        assert acted.error is not None
        assert acted.error["code"] == code
        assert page.actions == []
        assert app.dispatch.pending() == 0
    finally:
        await app.close()


@pytest.mark.parametrize(
    "action",
    (
        {"type": "navigate", "url": 123},
        {"type": "click", "element_id": "el_go", "wait_for": 123},
        {"type": "fill", "element_id": "el_go", "value": 123},
        {"type": "press", "key": 123},
        {"type": "upload", "element_id": "el_go", "file_ref": 123},
        {"type": "click", "element_id": "el_go", "snapshot_id": 99},
    ),
)
async def test_invalid_action_fields_never_claim(tmp_path: Path, action: dict[str, object]) -> None:
    page = FakePage(url="https://example.com/", elements=(_button(),))
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        acted = await app.tools.dispatch("page_act", {"session_id": session, "actions": [action]})
        assert acted.ok is False
        assert acted.error is not None
        assert acted.error["code"] == ErrorCode.TOOL_ACTION_INVALID
        assert page.actions == []
        assert app.dispatch.pending() == 0
    finally:
        await app.close()


class CrashAfterClickPage(FakePage):
    async def click(
        self,
        selector: str,
        *,
        wait_for_navigation: bool = False,
        frame_id: str = "f0",
    ) -> Any:
        await super().click(selector, wait_for_navigation=wait_for_navigation, frame_id=frame_id)
        raise RuntimeError("tab crashed after the click landed")


async def test_act_post_click_crash_unknown(tmp_path: Path) -> None:
    page = CrashAfterClickPage(url="https://example.com/", elements=(_button(),))
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        acted = await app.tools.dispatch(
            "page_act",
            {"session_id": session, "actions": [{"type": "click", "element_id": "el_go"}]},
        )
        assert acted.ok is True, acted.error
        assert acted.data is not None
        data = acted.data
        assert data["dispatched"] is True
        assert data["safe_to_retry_action"] is False
        assert data["partial"] is True
        assert data["stop_reason"] == "error"
        assert str(data["dispatch_id"]).startswith("d_")
        entry = _entry(data)
        assert entry["status"] == "error"
        assert entry["code"] == ErrorCode.ACTION_OUTCOME_UNKNOWN
        assert entry["cause"] == ErrorCode.INTERNAL_ERROR
        assert entry["dispatched"] is True
        assert entry["outcome_unknown"] is True
        assert entry["safe_to_retry_action"] is False
        assert page.actions == ["click:#go"]
        reconciled = await app.tools.dispatch(
            "page_reconcile",
            {"session_id": session, "dispatch_id": data["dispatch_id"]},
        )
        assert reconciled.data is not None
        assert reconciled.data["outcome"] == "unknown"
        assert reconciled.data["evidence"]["ledger_state"] == "committed"
        assert page.actions == ["click:#go"]
    finally:
        await app.close()


async def test_blocked_navigate_is_released_and_reconciles_not_applied(tmp_path: Path) -> None:
    page = FakePage(url="https://example.com/", elements=(_button(),))
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        acted = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session,
                "actions": [{"type": "navigate", "url": "file:///etc/passwd"}],
            },
        )
        assert acted.ok is True, acted.error
        assert acted.data is not None
        data = acted.data
        assert data["dispatched"] is False
        assert data["safe_to_retry_action"] is True
        assert data["stop_reason"] == "error"
        entry = _entry(data)
        assert entry["code"] == ErrorCode.POLICY_BLOCKED
        assert entry["dispatched"] is False
        assert entry["outcome_unknown"] is False
        assert page.actions == []
        assert page.url == "https://example.com/"
        record = app.dispatch.get(str(data["dispatch_id"]))
        assert record is not None
        assert record.state != "committed"
        assert record.state == "released"
        assert record.dispatched is False
        assert app.dispatch.pending() == 0
        reconciled = await app.tools.dispatch(
            "page_reconcile",
            {"session_id": session, "dispatch_id": data["dispatch_id"]},
        )
        assert reconciled.data is not None
        assert reconciled.data["outcome"] == "not_applied"
        assert reconciled.data["redispatched"] is False
    finally:
        await app.close()


async def test_click_with_supported_wait_condition_waits_after_dispatch(tmp_path: Path) -> None:
    page = FakePage(url="https://example.com/", elements=(_button(),))
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        acted = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session,
                "actions": [{"type": "click", "element_id": "el_go", "wait_for": "network_idle"}],
            },
        )
        assert acted.ok is True, acted.error
        assert acted.data is not None
        assert page.actions == ["click:#go"]
        assert _entry(acted.data)["status"] == "ok"
    finally:
        await app.close()


class CrashOnSecondSignaturePage(FakePage):
    """The boundary gate passes; the in-batch recheck crashes before any dispatch."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.signature_calls = 0

    async def page_signature(self) -> Any:
        self.signature_calls += 1
        if self.signature_calls >= 3:
            raise RuntimeError("signature adapter crashed")
        return await super().page_signature()


async def test_pre_dispatch_crash_is_a_plain_error_with_released_claim(tmp_path: Path) -> None:
    page = CrashOnSecondSignaturePage(url="https://example.com/", elements=(_button(),))
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        acted = await app.tools.dispatch(
            "page_act",
            {"session_id": session, "actions": [{"type": "click", "element_id": "el_go"}]},
        )
        assert acted.ok is False
        assert acted.error is not None
        assert acted.error["code"] == ErrorCode.INTERNAL_ERROR
        assert "dispatch_id" not in acted.error["details"]
        assert page.actions == []
        assert app.dispatch.pending() == 0
    finally:
        await app.close()


class CrashAfterClickExtractor(FakeExtractor):
    async def extract(self, page: Any, options: Any) -> Any:
        if getattr(page, "actions", []):
            raise RuntimeError("snapshot crashed after the click")
        return await super().extract(page, options)


async def test_post_click_observe_failure_keeps_dispatch_id(tmp_path: Path) -> None:
    page = FakePage(url="https://example.com/", elements=(_button(),))
    clock = FakeClock()
    app = await build_app(
        Config(
            real_io=False,
            autonomy=Autonomy.FULL,
            artifact_root=tmp_path / "a",
            upload_root=tmp_path / "u",
        ),
        driver=FakeBrowserDriver(page),
        extractor=CrashAfterClickExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        session = await _open(app)
        acted = await app.tools.dispatch(
            "page_act",
            {"session_id": session, "actions": [{"type": "click", "element_id": "el_go"}]},
        )
        assert acted.ok is False
        assert acted.error is not None
        assert acted.error["code"] == ErrorCode.ACTION_OUTCOME_UNKNOWN
        details = acted.error["details"]
        assert details["code"] == ErrorCode.INTERNAL_ERROR
        assert details["dispatched"] is True
        assert details["safe_to_retry_action"] is False
        assert str(details["dispatch_id"]).startswith("d_")
        assert page.actions == ["click:#go"]
        record = app.dispatch.get(str(details["dispatch_id"]))
        assert record is not None
        assert record.state == "committed"
        assert record.outcome == "unknown"
    finally:
        await app.close()


class CancelledClickPage(FakePage):
    async def click(
        self,
        selector: str,
        *,
        wait_for_navigation: bool = False,
        frame_id: str = "f0",
    ) -> Any:
        raise asyncio.CancelledError


async def test_cancelled_act_commits_unknown_and_re_raises(tmp_path: Path) -> None:
    page = CancelledClickPage(url="https://example.com/", elements=(_button(),))
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        with pytest.raises(asyncio.CancelledError):
            await app.tools.dispatch(
                "page_act",
                {"session_id": session, "actions": [{"type": "click", "element_id": "el_go"}]},
            )
        assert app.dispatch.pending() == 0
    finally:
        await app.close()


class ChallengeOnFillPage(FakePage):
    """A fill raises a challenge; the submit step must recheck and never click."""

    async def fill(self, selector: str, value: str, *, frame_id: str = "f0") -> None:
        await super().fill(selector, value, frame_id=frame_id)
        self.elements = (
            Element(
                id="el_captcha",
                ref=1,
                kind="button",
                role="button",
                tag="button",
                name="CAPTCHA verification",
                text="CAPTCHA verification",
                state=ElementState(),
                attributes=Attributes(),
                selector="#captcha",
            ),
        )
        self.text_blocks = (
            TextBlock(id="tx_c", kind="paragraph", tag="p", text="Please complete the CAPTCHA"),
        )


def _form_page() -> FakePage:
    email = Element(
        id="el_email",
        ref=1,
        kind="input",
        role="textbox",
        tag="input",
        name="Email",
        text="",
        state=ElementState(required=True),
        attributes=Attributes(name="email", type="email", form="f_1"),
        bindings=Bindings(form_id="f_1", field_name="email"),
        selector="#email",
    )
    submit = Element(
        id="el_submit",
        ref=2,
        kind="submit",
        role="button",
        tag="button",
        name="Create",
        text="Create",
        state=ElementState(),
        attributes=Attributes(type="submit", form="f_1"),
        bindings=Bindings(form_id="f_1"),
        actions=(ElementAction(op="submit", form_id="f_1"),),
        selector="#submit",
    )
    form = Form(
        id="f_1",
        name="signup",
        action="/register",
        method="POST",
        enctype="application/x-www-form-urlencoded",
        fields=(
            Field(
                element_id="el_email",
                name="email",
                type="email",
                required=True,
                constraints=Constraints(required=True, min_length=3),
            ),
        ),
        submit=("el_submit",),
    )
    return FakePage(elements=(email, submit), forms=(form,))


async def test_invoke_mid_plan_challenge_stops_before_submit(tmp_path: Path) -> None:
    template = _form_page()
    page = ChallengeOnFillPage(url="https://example.com/")
    page.elements = template.elements
    page.forms = template.forms
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        invoked = await app.tools.dispatch(
            "page_invoke",
            {
                "session_id": session,
                "element_id": "el_submit",
                "values": {"email": "a@b.c"},
            },
        )
        assert invoked.ok is False
        assert invoked.error is not None
        assert invoked.error["code"] == ErrorCode.AUTH_REQUIRED
        assert page.actions == ["fill:#email:a@b.c"]
        assert app.dispatch.pending() == 0
    finally:
        await app.close()


class NotActionablePage(FakePage):
    """The adapter states that its actionability failure happened before input."""

    async def click(
        self,
        selector: str,
        *,
        wait_for_navigation: bool = False,
        frame_id: str = "f0",
    ) -> Any:
        raise PageHandError(
            ErrorCode.ELEMENT_NOT_ACTIONABLE,
            "element is not actionable",
            dispatched=False,
        )


async def test_adapter_declared_not_dispatched_keeps_safe_retry(tmp_path: Path) -> None:
    page = NotActionablePage(url="https://example.com/", elements=(_button(),))
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        acted = await app.tools.dispatch(
            "page_act",
            {"session_id": session, "actions": [{"type": "click", "element_id": "el_go"}]},
        )
        assert acted.ok is True, acted.error
        assert acted.data is not None
        data = acted.data
        assert data["dispatched"] is False
        assert data["safe_to_retry_action"] is True
        entry = _entry(data)
        assert entry["code"] == ErrorCode.ELEMENT_NOT_ACTIONABLE
        assert entry["dispatched"] is False
        assert entry["outcome_unknown"] is False
        assert page.actions == []
        assert app.dispatch.pending() == 0
    finally:
        await app.close()
