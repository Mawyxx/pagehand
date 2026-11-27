"""M3-S4 — OAuth URL redaction (T-394), value-free idempotency (T-395/T-132)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from pagehand.application.events import EventService
from pagehand.application.idempotency import IdempotencyStore
from pagehand.composition import App, build_app
from pagehand.config import Autonomy, Config, Toolset
from pagehand.domain.model import Attributes, Element, ElementState, Navigation
from pagehand.domain.redact import redact_url, redact_urls
from pagehand.domain.trace import TraceEntry, TraceJournal
from pagehand.interfaces.mcp.payloads import nav_payload
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.handoff import FakeConsole, FakeTimer, FakeTokenSource
from tests.fakes.keys import FakeKeyBackend
from tests.fakes.secrets import FakeSecretSource
from tests.fakes.storage import FakeStorageOps

SECRET = "never-persist-me"
AUTH_URL = (
    "https://idp.test/cb?code=CODE123&state=STATE456&SAMLResponse=SAML789"
    "&access_token=AT&id_token=IT&refresh_token=RT&keep=visible"
)


def test_t394_url_redaction_masks_oauth_and_saml_values() -> None:
    masked = redact_url(AUTH_URL)
    for value in ("CODE123", "STATE456", "SAML789", "AT", "IT", "RT"):
        assert value not in masked
    assert "keep=visible" in masked
    assert "code=***" in masked


def test_t394_fragment_tokens_are_redacted_too() -> None:
    masked = redact_url("https://app.test/#access_token=AT&id_token=IT&tab=home")
    assert "AT" not in masked and "IT" not in masked
    assert "tab=home" in masked


def test_t394_userinfo_is_removed() -> None:
    masked = redact_url("https://user:pass@example.test/path?code=X")
    assert "user" not in masked and "pass" not in masked
    assert masked.startswith("https://example.test/path")


def test_t394_trace_and_navigation_payload_are_clean() -> None:
    trace = TraceJournal()
    entry = TraceEntry(
        seq=0,
        tool="page_nav",
        action="goto",
        element_id=None,
        url_before="https://app.test/",
        url_after=AUTH_URL,
        status="ok",
        navigation_id="nav_1",
        snapshot_id=None,
        duration_ms=1,
        result="ok",
    )
    trace.append(entry)
    tail = json.dumps(trace.tail())
    assert "CODE123" not in tail and "SAML789" not in tail

    model = SimpleNamespace(
        page_revision="r1",
        revision={},
        cached=False,
        to_dict=lambda: {
            "url": AUTH_URL,
            "final_url": AUTH_URL,
            "title": "x",
            "navigation": None,
        },
    )
    navigation = Navigation(
        navigation_id="nav_1",
        from_url="https://app.test/",
        to_url=AUTH_URL,
        status=200,
        duration_ms=1,
    )
    payload = nav_payload(navigation, model)  # type: ignore[arg-type]
    encoded = json.dumps(payload)
    assert "CODE123" not in encoded and "SAML789" not in encoded


def test_t394_event_navigation_is_redacted() -> None:
    clock = FakeClock()
    events = EventService(clock)
    session = SimpleNamespace(session_id="s1", tab_id="tab1")
    navigation = Navigation(
        navigation_id="nav_1",
        from_url=AUTH_URL,
        to_url=AUTH_URL,
        status=200,
        duration_ms=1,
    )
    events.record_navigation(session, navigation)  # type: ignore[arg-type]
    rows = events.pull("s1", None, 10)
    encoded = json.dumps([row.to_dict() for row in rows])
    assert "CODE123" not in encoded and "SAML789" not in encoded


def test_t395_idempotency_store_keeps_a_keyed_hash_and_status_only() -> None:
    store = IdempotencyStore(b"k" * 32)
    store.put("login", {"password": SECRET}, {"status": "ok"})
    assert store.get("login", {"password": SECRET}) == {"status": "ok"}
    seen = store._seen  # noqa: SLF001 - the store is the owner under test
    assert len(seen) == 1
    key = next(iter(seen))
    assert len(key) == 64 and all(char in "0123456789abcdef" for char in key)
    assert SECRET not in json.dumps(seen)


def _login_page() -> FakePage:
    return FakePage(
        url="https://app.test/login",
        elements=(
            Element(
                id="el_password",
                ref=1,
                kind="input",
                role="textbox",
                tag="input",
                name="Password",
                text="",
                state=ElementState(),
                attributes=Attributes(name="password", type="password"),
                selector="#password",
            ),
        ),
    )


async def _app(tmp_path: Path, page: FakePage) -> App:
    clock = FakeClock()
    return await build_app(
        Config(
            real_io=False,
            durable_profiles=True,
            db_path=tmp_path / "pagehand.db",
            autonomy=Autonomy.ASSISTED,
            toolset=Toolset.STATE,
        ),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
        storage_ops=FakeStorageOps(),
        secret_source=FakeSecretSource({"env:SITE_PASSWORD": SECRET}),
        console=FakeConsole(),
        timer=FakeTimer(),
        tokens=FakeTokenSource(),
    )


async def test_t132_secret_fill_never_reaches_audit_trace_or_disk(tmp_path: Path) -> None:
    page = _login_page()
    app = await _app(tmp_path, page)
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        added = await app.tools.dispatch(
            "page_secret",
            {
                "action": "add",
                "source": "env",
                "name": "SITE_PASSWORD",
                "allowed_origins": ["https://app.test"],
            },
        )
        assert added.ok is True, added.error
        assert added.data is not None
        filled = await app.tools.dispatch(
            "page_secret",
            {
                "action": "fill",
                "handle": added.data["handle"],
                "session_id": session_id,
                "element_id": "el_password",
            },
        )
        assert filled.ok is True, filled.error
        assert any(SECRET in action for action in page.actions)
        assert SECRET not in json.dumps(app.audit.tail())
        assert SECRET not in json.dumps(app.sessions.get(session_id).trace.tail())
        db = (tmp_path / "pagehand.db").read_bytes()
        assert SECRET.encode() not in db
    finally:
        await app.close()


async def test_t394_observe_and_session_urls_are_redacted(tmp_path: Path) -> None:
    page = FakePage(url=AUTH_URL)
    app = await _app(tmp_path, page)
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        assert "CODE123" not in json.dumps(opened.data)
        read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        assert read.ok is True, read.error
        encoded = json.dumps(read.data)
        assert "CODE123" not in encoded and "SAML789" not in encoded
        assert redact_urls({"url": AUTH_URL})["url"].count("***") >= 3
    finally:
        await app.close()
