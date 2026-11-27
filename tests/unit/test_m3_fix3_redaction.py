"""M3-FIX3 — URL tokens never escape a tool envelope (T-401)."""

from __future__ import annotations

import json
from pathlib import Path

from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.model import (
    Attributes,
    Element,
    ElementState,
    Form,
    PageError,
    Target,
)
from pagehand.domain.redact import redact_urls
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend

TOKEN = "TOPSECRET999"
AUTH_URL = f"https://app.test/reset?token={TOKEN}#access_token={TOKEN}"


def _link() -> Element:
    return Element(
        id="el_link",
        ref=1,
        kind="link",
        role="link",
        tag="a",
        name="Reset",
        text="Reset",
        state=ElementState(),
        attributes=Attributes(href=AUTH_URL),
        target=Target(href=AUTH_URL),
        selector="#link",
    )


def _form() -> Form:
    return Form(id="f1", name="login", action=AUTH_URL, method="post", enctype=None)


def _page() -> FakePage:
    page = FakePage(
        url=AUTH_URL,
        elements=(_link(),),
        forms=(_form(),),
        page_errors=(PageError("boom", url=AUTH_URL),),
    )
    page.click_navigates_to = AUTH_URL
    return page


async def _app(tmp_path: Path, page: FakePage) -> App:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False, artifact_root=tmp_path / "artifacts"),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
    )


async def _session(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open"})
    assert opened.ok is True, opened.error
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


def _clean(payload: object) -> None:
    assert TOKEN not in json.dumps(payload)


async def test_redact_owner_covers_href_action_and_shared_tokens() -> None:
    cleaned = redact_urls(
        {
            "href": AUTH_URL,
            "action": AUTH_URL,
            "nested": [{"target": {"href": AUTH_URL}}],
        }
    )
    _clean(cleaned)
    assert "reset" in cleaned["href"]
    from pagehand.domain.redact import is_sensitive

    for key in ("otp", "one_time_code", "card_number", "cvv", "ssn", "pin", "pin_code"):
        assert is_sensitive(key) is True, key
    assert is_sensitive("shipping") is False
    assert is_sensitive("discard") is False


async def test_read_modes_never_expose_a_token(tmp_path: Path) -> None:
    app = await _app(tmp_path, _page())
    try:
        session_id = await _session(app)
        for mode in ("observe", "snapshot", "text", "find", "outline", "ax"):
            args: dict[str, object] = {"mode": mode, "session_id": session_id}
            if mode == "find":
                args["query"] = "role=link"
            result = await app.tools.dispatch("page_read", args)
            assert result.ok is True, (mode, result.error)
            _clean(result.data)
    finally:
        await app.close()


async def test_act_invoke_nav_envelopes_never_expose_a_token(tmp_path: Path) -> None:
    app = await _app(tmp_path, _page())
    try:
        session_id = await _session(app)
        act = await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "click", "element_id": "el_link"}]},
        )
        assert act.ok is True, act.error
        _clean(act.data)

        invoke = await app.tools.dispatch(
            "page_invoke", {"session_id": session_id, "element_id": "el_link"}
        )
        assert invoke.ok is True, invoke.error
        _clean(invoke.data)

        nav = await app.tools.dispatch(
            "page_nav", {"action": "goto", "session_id": session_id, "url": AUTH_URL}
        )
        assert nav.ok is True, nav.error
        _clean(nav.data)
    finally:
        await app.close()
