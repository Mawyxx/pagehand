"""T-040…T-044, T-349 — semantic form invoke, dry-run, idempotency, one-call result."""

from __future__ import annotations

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.errors import ErrorCode
from pagehand.domain.model import (
    Attributes,
    Bindings,
    Constraints,
    Element,
    ElementAction,
    ElementState,
    Field,
    Form,
    PageError,
)
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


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
    password = Element(
        id="el_password",
        ref=2,
        kind="input",
        role="textbox",
        tag="input",
        name="Password",
        text="",
        state=ElementState(required=True),
        attributes=Attributes(name="password", type="password", form="f_1"),
        bindings=Bindings(form_id="f_1", field_name="password"),
        selector="#password",
    )
    submit = Element(
        id="el_submit",
        ref=3,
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
            Field(
                element_id="el_password",
                name="password",
                type="password",
                required=True,
                constraints=Constraints(required=True, min_length=8),
            ),
        ),
        submit=("el_submit",),
    )
    return FakePage(elements=(email, password, submit), forms=(form,))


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
    result = await app.tools.dispatch("page_session", {"action": "open"})
    assert result.data is not None
    return str(result.data["session"]["session_id"])


async def test_form_invoke_fills_and_submits_once() -> None:
    page = _form_page()
    app = await _app(page)
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_invoke",
            {
                "session_id": session_id,
                "element_id": "el_submit",
                "values": {"email": "a@b.c", "password": "GoodPass123"},
            },
        )
        assert result.ok is True, result.error
        assert page.actions == [
            "fill:#email:a@b.c",
            "fill:#password:GoodPass123",
            "click:#submit",
        ]
        assert result.data is not None
        assert result.data["operation"] == "submit"
        assert result.data["page"]["snapshot_id"]
        assert "diff" in result.data
        assert "next_actions" in result.data
    finally:
        await app.close()


async def test_dry_run_does_not_dispatch() -> None:
    page = _form_page()
    app = await _app(page)
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_invoke",
            {
                "session_id": session_id,
                "element_id": "el_submit",
                "values": {"email": "a@b.c", "password": "GoodPass123"},
                "dry_run": True,
            },
        )
        assert result.ok is True
        assert page.actions == []
        assert result.data is not None
        assert result.data["plan"]["operation"] == "submit"
    finally:
        await app.close()


async def test_idempotency_prevents_double_submit() -> None:
    page = _form_page()
    app = await _app(page)
    try:
        session_id = await _open(app)
        payload = {
            "session_id": session_id,
            "element_id": "el_submit",
            "values": {"email": "a@b.c", "password": "GoodPass123"},
            "idempotency_key": "reg-1",
        }
        first = await app.tools.dispatch("page_invoke", payload)
        second = await app.tools.dispatch("page_invoke", payload)
        assert first.ok is True
        assert second.ok is True
        assert page.actions.count("click:#submit") == 1
    finally:
        await app.close()


async def test_missing_required_field_is_form_invalid() -> None:
    page = _form_page()
    app = await _app(page)
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_invoke",
            {
                "session_id": session_id,
                "element_id": "el_submit",
                "values": {"email": "a@b.c"},
            },
        )
        assert result.ok is False
        assert result.error is not None
        assert result.error["code"] == ErrorCode.FORM_INVALID
        assert page.actions == []
    finally:
        await app.close()


async def test_post_dispatch_failure_is_outcome_unknown() -> None:
    page = _form_page()
    page.click_failures = 1
    app = await _app(page)
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_invoke",
            {
                "session_id": session_id,
                "element_id": "el_submit",
                "values": {"email": "a@b.c", "password": "GoodPass123"},
            },
        )
        assert result.ok is False
        assert result.error is not None
        assert result.error["code"] == ErrorCode.ACTION_OUTCOME_UNKNOWN
        assert result.error["details"]["safe_to_retry_action"] is False
    finally:
        await app.close()


async def test_invalid_value_dispatches_no_partial_writes() -> None:
    page = _form_page()
    app = await _app(page)
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_invoke",
            {
                "session_id": session_id,
                "element_id": "el_submit",
                "values": {"email": "a@b.c", "password": "short"},
            },
        )
        assert result.ok is False
        assert result.error is not None
        assert result.error["code"] == ErrorCode.FORM_INVALID
        assert page.actions == []
    finally:
        await app.close()


async def test_injection_payload_is_filled_as_data() -> None:
    page = _form_page()
    app = await _app(page)
    try:
        session_id = await _open(app)
        payload = '"><script>alert(1)</script>'
        result = await app.tools.dispatch(
            "page_invoke",
            {
                "session_id": session_id,
                "element_id": "el_submit",
                "values": {"email": payload, "password": "GoodPass123"},
            },
        )
        assert result.ok is True, result.error
        assert f"fill:#email:{payload}" in page.actions
        assert "click:#submit" in page.actions
    finally:
        await app.close()


async def test_invoke_one_call_contains_page_diff_next_actions_errors() -> None:
    page = _form_page()
    page.page_errors = (PageError(message="Invalid password", url=page.url),)
    app = await _app(page)
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_invoke",
            {
                "session_id": session_id,
                "element_id": "el_submit",
                "values": {"email": "a@b.c", "password": "GoodPass123"},
            },
        )
        assert result.ok is True, result.error
        assert result.data is not None
        assert result.data["page"]["snapshot_id"]
        assert "diff" in result.data
        assert "next_actions" in result.data
        assert result.data["errors"] == [
            {"message": "Invalid password", "url": page.url, "line": 0, "column": 0}
        ]
    finally:
        await app.close()


async def test_link_invoke_navigates_without_click() -> None:
    link = Element(
        id="el_terms",
        ref=1,
        kind="link",
        role="link",
        tag="a",
        name="Terms",
        text="Terms",
        state=ElementState(),
        attributes=Attributes(href="https://example.com/terms"),
        selector="#terms",
    )
    page = FakePage(elements=(link,))
    app = await _app(page)
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_invoke",
            {"session_id": session_id, "element_id": "el_terms"},
        )
        assert result.ok is True, result.error
        assert page.actions == []
        assert page.url == "https://example.com/terms"
    finally:
        await app.close()


async def test_button_without_form_produces_click_only_plan() -> None:
    button = Element(
        id="el_menu",
        ref=1,
        kind="button",
        role="button",
        tag="button",
        name="Menu",
        text="Menu",
        state=ElementState(),
        attributes=Attributes(type="button"),
        actions=(ElementAction(op="click"),),
        selector="#menu",
    )
    page = FakePage(elements=(button,))
    app = await _app(page)
    try:
        session_id = await _open(app)
        result = await app.tools.dispatch(
            "page_invoke",
            {"session_id": session_id, "element_id": "el_menu", "dry_run": True},
        )
        assert result.ok is True, result.error
        assert result.data is not None
        assert result.data["plan"]["operation"] == "click"
        assert list(result.data["plan"]["steps"]) == [
            {"op": "click", "element_id": "el_menu", "field": None, "value": None}
        ]
    finally:
        await app.close()
