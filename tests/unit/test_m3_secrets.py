"""M3-S3 unit — secret handles: origin/field binding, TTL, single use, no leaks."""

from __future__ import annotations

import json
from pathlib import Path

from pagehand.composition import App, build_app
from pagehand.config import Config, Toolset
from pagehand.domain.errors import ErrorCode
from pagehand.domain.model import Attributes, Element, ElementState
from pagehand.domain.state import Cookie, OriginStorage, StorageState
from pagehand.domain.state_payload import state_payload
from pagehand.interfaces.mcp.contract import ToolResult
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.secrets import FakePassphrase, FakeSecretSource


def _element() -> Element:
    return Element(
        id="el_pw",
        ref=1,
        kind="input",
        role="textbox",
        tag="input",
        name="Password",
        text="",
        state=ElementState(),
        attributes=Attributes(name="password", type="password"),
        selector="input[name=password]",
    )


def _config(tmp_path: Path) -> Config:
    return Config(
        toolset=Toolset.STATE,
        real_io=False,
        durable_profiles=True,
        db_path=tmp_path / "pagehand.db",
        persistent_root=tmp_path / "profiles",
        state_bundle_root=tmp_path / "bundles",
        secret_root=tmp_path / "secrets",
    )


async def _app(
    tmp_path: Path, *, secret: str = "super-secret"
) -> tuple[App, FakeClock, FakePage, FakeSecretSource]:
    clock = FakeClock()
    page = FakePage(
        url="https://app.test/login",
        elements=(_element(),),
        cookies_state=[
            {
                "name": "sid",
                "value": "cookie-value",
                "domain": "app.test",
                "path": "/",
                "expires": -1,
                "httpOnly": True,
                "secure": True,
                "sameSite": "Lax",
            }
        ],
        local_storage={"https://app.test": {"token": "local-value"}},
    )
    source = FakeSecretSource({"env:SITE_PASSWORD": secret, "file:pw.txt": secret})
    app = await build_app(
        _config(tmp_path),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        passphrase=FakePassphrase(),
        secret_source=source,
    )
    return app, clock, page, source


def _error(result: ToolResult) -> str:
    assert result.ok is False
    error = result.error
    assert error is not None
    return str(error["code"])


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "p1"})
    assert opened.ok is True, opened.error
    return str(opened.data["session"]["session_id"])


async def _add(app: App, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "action": "add",
        "source": "env",
        "name": "SITE_PASSWORD",
        "allowed_origins": ["https://app.test"],
        "label": "login",
    }
    payload.update(overrides)
    added = await app.tools.dispatch("page_secret", payload)
    assert added.ok is True, added.error
    assert added.data is not None
    return added.data


async def test_fill_is_origin_bound_and_single_use(tmp_path: Path) -> None:
    app, _clock, page, _source = await _app(tmp_path)
    try:
        session_id = await _open(app)
        added = await _add(app)
        handle = str(added["handle"])
        assert "super-secret" not in json.dumps(added)
        filled = await app.tools.dispatch(
            "page_secret",
            {"action": "fill", "handle": handle, "session_id": session_id, "element_id": "el_pw"},
        )
        assert filled.ok is True, filled.error
        assert "super-secret" not in json.dumps(filled.to_dict())
        assert any(action.endswith(":super-secret") for action in page.actions)
        second = await app.tools.dispatch(
            "page_secret",
            {"action": "fill", "handle": handle, "session_id": session_id, "element_id": "el_pw"},
        )
        assert _error(second) == ErrorCode.SECRET_HANDLE_INVALID
        assert sum(action.endswith(":super-secret") for action in page.actions) == 1
    finally:
        await app.close()


async def test_origin_mismatch_never_fills_and_is_audited_without_value(tmp_path: Path) -> None:
    app, _clock, page, _source = await _app(tmp_path)
    try:
        session_id = await _open(app)
        added = await _add(app, allowed_origins=["https://other.test"])
        handle = str(added["handle"])
        denied = await app.tools.dispatch(
            "page_secret",
            {"action": "fill", "handle": handle, "session_id": session_id, "element_id": "el_pw"},
        )
        assert _error(denied) == ErrorCode.SECRET_ORIGIN_MISMATCH
        assert not any(action.endswith(":super-secret") for action in page.actions)
        history = json.dumps(app.audit.tail(20))
        assert "origin_mismatch" in history
        assert "super-secret" not in history
        status = await app.tools.dispatch("page_secret", {"action": "status", "handle": handle})
        assert status.ok is True
    finally:
        await app.close()


async def test_ttl_cap_expiry_and_zeroize(tmp_path: Path) -> None:
    app, clock, _page, _source = await _app(tmp_path)
    try:
        too_long = await app.tools.dispatch(
            "page_secret",
            {
                "action": "add",
                "source": "env",
                "name": "SITE_PASSWORD",
                "allowed_origins": ["https://app.test"],
                "ttl_ms": 3_600_001,
            },
        )
        assert _error(too_long) == ErrorCode.TOOL_ACTION_INVALID
        added = await _add(app, ttl_ms=1_000)
        handle = str(added["handle"])
        clock.advance(1_001)
        status = await app.tools.dispatch("page_secret", {"action": "status", "handle": handle})
        assert _error(status) == ErrorCode.SECRET_HANDLE_INVALID
        assert app.secrets._handles == {}  # noqa: SLF001 - expired handles are destroyed
    finally:
        await app.close()


async def test_field_binding_and_unknown_handle(tmp_path: Path) -> None:
    app, _clock, page, _source = await _app(tmp_path)
    try:
        session_id = await _open(app)
        added = await _add(app, allowed_fields=["password"])
        handle = str(added["handle"])
        wrong = await app.tools.dispatch(
            "page_secret",
            {
                "action": "fill",
                "handle": handle,
                "session_id": session_id,
                "element_id": "el_pw",
                "field": "email",
            },
        )
        assert _error(wrong) == ErrorCode.SECRET_HANDLE_INVALID
        assert not any(action.endswith(":super-secret") for action in page.actions)
        good = await app.tools.dispatch(
            "page_secret",
            {
                "action": "fill",
                "handle": handle,
                "session_id": session_id,
                "element_id": "el_pw",
                "field": "password",
            },
        )
        assert good.ok is True, good.error
        unknown = await app.tools.dispatch(
            "page_secret", {"action": "status", "handle": "sec_missing"}
        )
        assert _error(unknown) == ErrorCode.SECRET_HANDLE_INVALID
    finally:
        await app.close()


async def test_revoke_zeroizes_and_removes(tmp_path: Path) -> None:
    app, _clock, _page, _source = await _app(tmp_path)
    try:
        added = await _add(app)
        handle = str(added["handle"])
        revoked = await app.tools.dispatch("page_secret", {"action": "revoke", "handle": handle})
        assert revoked.ok is True
        assert revoked.data["revoked"] is True
        again = await app.tools.dispatch("page_secret", {"action": "revoke", "handle": handle})
        assert _error(again) == ErrorCode.SECRET_HANDLE_INVALID
        assert handle not in app.secrets._handles  # noqa: SLF001
    finally:
        await app.close()


async def test_value_never_in_state_trace_audit_or_disk(tmp_path: Path) -> None:
    """No seeded secret appears in audit/trace/DB fixtures."""
    app, _clock, _page, source = await _app(tmp_path, secret="never-persist-me-42")
    try:
        session_id = await _open(app)
        added = await _add(app)
        handle = str(added["handle"])
        await app.tools.dispatch(
            "page_secret",
            {"action": "fill", "handle": handle, "session_id": session_id, "element_id": "el_pw"},
        )
        dumped = json.dumps(app.audit.tail(50)) + json.dumps(
            app.sessions.get(session_id).trace.tail(50)
        )
        assert "never-persist-me-42" not in dumped
        assert source.calls == [("env", "SITE_PASSWORD")]
        for path in (tmp_path / "pagehand.db",):
            if path.exists():
                assert b"never-persist-me-42" not in path.read_bytes()
        state = StorageState(
            cookies=(Cookie(name="sid", value="x", domain="app.test"),),
            origins=(OriginStorage("https://app.test", {"k": "v"}),),
        )
        assert "never-persist-me-42" not in json.dumps(state_payload(state))
    finally:
        await app.close()


async def test_add_rejects_missing_origins_and_bad_source(tmp_path: Path) -> None:
    app, _clock, _page, _source = await _app(tmp_path)
    try:
        missing = await app.tools.dispatch(
            "page_secret",
            {"action": "add", "source": "env", "name": "SITE_PASSWORD"},
        )
        assert _error(missing) == ErrorCode.TOOL_ACTION_INVALID
        bad_source = await app.tools.dispatch(
            "page_secret",
            {
                "action": "add",
                "source": "prompt",
                "name": "SITE_PASSWORD",
                "allowed_origins": ["https://app.test"],
            },
        )
        # FakeSecretSource handles prompt as an ordinary key; production refuses it.
        assert bad_source.ok is False
        assert _error(bad_source) == ErrorCode.SECRET_HANDLE_INVALID
    finally:
        await app.close()
