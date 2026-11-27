"""M3-FIX4 — the wire envelope and its meta never carry a URL credential (T-401)."""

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
from pagehand.domain.redact import redact_url
from pagehand.interfaces.mcp.contract import ToolResult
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


def _page() -> FakePage:
    page = FakePage(
        url=AUTH_URL,
        elements=(_link(),),
        forms=(Form(id="f1", name="login", action=AUTH_URL, method="post", enctype=None),),
        page_errors=(PageError("boom", url=AUTH_URL),),
    )
    page.click_navigates_to = AUTH_URL
    return page


async def _app(tmp_path: Path, page: FakePage) -> App:
    clock = FakeClock()
    return await build_app(
        Config(
            real_io=False,
            artifact_root=tmp_path / "artifacts",
            persistent_root=tmp_path / "profiles",
        ),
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


def _wire_clean(result: ToolResult) -> None:
    assert TOKEN not in json.dumps(result.to_dict())


async def test_meta_is_built_from_the_cleaned_payload(tmp_path: Path) -> None:
    """The router must not re-read raw data after clean_envelope (P0)."""
    app = await _app(tmp_path, _page())
    try:
        session_id = await _session(app)
        for mode in ("observe", "snapshot"):
            result = await app.tools.dispatch("page_read", {"mode": mode, "session_id": session_id})
            assert result.ok is True, (mode, result.error)
            _wire_clean(result)
            assert result.meta.get("url") is not None
            assert TOKEN not in json.dumps(result.meta)
    finally:
        await app.close()


async def test_act_invoke_nav_wire_envelopes_never_expose_a_token(tmp_path: Path) -> None:
    app = await _app(tmp_path, _page())
    try:
        session_id = await _session(app)
        act = await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "click", "element_id": "el_link"}]},
        )
        assert act.ok is True, act.error
        _wire_clean(act)

        invoke = await app.tools.dispatch(
            "page_invoke", {"session_id": session_id, "element_id": "el_link"}
        )
        assert invoke.ok is True, invoke.error
        _wire_clean(invoke)

        nav = await app.tools.dispatch(
            "page_nav", {"action": "goto", "session_id": session_id, "url": AUTH_URL}
        )
        assert nav.ok is True, nav.error
        _wire_clean(nav)
    finally:
        await app.close()


def test_query_denylist_uses_is_sensitive_and_oauth_saml_set() -> None:
    values = {
        "accessToken": "CAMEL_AT",
        "user_token": "USER_TOK",
        "refreshToken": "CAMEL_RT",
        "client_secret": "CLIENT_SEC",
        "SAMLResponse": "SAML_ONE",
        "saml_response": "SAML_TWO",
        "assertion": "ASSERTION",
        "ticket": "TICKET",
        "code": "AUTH_CODE",
        "state": "STATE",
        "id_token": "ID_TOK",
    }
    query = "&".join(f"{key}={value}" for key, value in values.items())
    masked = redact_url(f"https://idp.test/cb?{query}&q=visible")
    for secret in values.values():
        assert secret not in masked, secret
    assert "q=visible" in masked
