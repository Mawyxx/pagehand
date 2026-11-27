"""M4 runtime transport — context options and profile-scoped application.

Playwright accepts ``proxy``/``http_credentials``/``client_certificates`` only at
context creation. These tests drive the real ``PlaywrightDriver`` against a fake
async-playwright module (asserting the exact kwargs), the ``SessionRegistry``
profile plan (asserting per-profile values, no reuse), and the honest
``requires_new_context`` boundary for a live session.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pagehand.adapters.playwright.driver import PlaywrightDriver
from pagehand.application.session import SessionRegistry
from pagehand.composition import App, build_app
from pagehand.config import Config
from pagehand.domain.transport_types import (
    BROWSER_CONTEXT_OPTION_KEYS,
    ApplyPlan,
    context_options,
)
from pagehand.ports.browser import BrowserOptions
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper, SeqIdGenerator
from tests.fakes.extractor import FakeExtractor


@dataclass
class FakePageObject:
    url: str = "about:blank"
    context: Any = None
    listeners: list[tuple[str, Any]] = field(default_factory=list)

    def on(self, event: str, handler: Any) -> None:
        self.listeners.append((event, handler))

    async def close(self) -> None:
        return None


class FakeContextObject:
    def __init__(self) -> None:
        self.pages: list[FakePageObject] = []

    async def new_page(self) -> FakePageObject:
        page = FakePageObject(context=self)
        self.pages.append(page)
        return page

    async def close(self) -> None:
        return None


class FakeBrowserObject:
    def __init__(self) -> None:
        self.context_kwargs: dict[str, object] = {}
        self.context = FakeContextObject()

    async def new_context(self, **kwargs: object) -> FakeContextObject:
        self.context_kwargs = dict(kwargs)
        return self.context

    async def close(self) -> None:
        return None


class FakeEngine:
    def __init__(self) -> None:
        self.browser = FakeBrowserObject()
        self.launch_kwargs: dict[str, object] = {}
        self.persistent_kwargs: dict[str, object] = {}
        self.context = FakeContextObject()

    async def launch(self, **kwargs: object) -> FakeBrowserObject:
        self.launch_kwargs = dict(kwargs)
        return self.browser

    async def launch_persistent_context(self, directory: str, **kwargs: object) -> Any:
        self.persistent_kwargs = dict(kwargs)
        return self.context


class FakePlaywright:
    def __init__(self) -> None:
        self.chromium = FakeEngine()

    async def start(self) -> FakePlaywright:
        return self

    async def stop(self) -> None:
        return None


def _install_playwright(monkeypatch: Any) -> FakePlaywright:
    fake = FakePlaywright()

    class _Starter:
        async def start(self) -> FakePlaywright:
            return fake

    def fake_manager() -> _Starter:
        return _Starter()

    monkeypatch.setattr("playwright.async_api.async_playwright", fake_manager)
    return fake


# --------------------------------------------------------------------------- driver
async def test_driver_passes_transport_options_to_the_context(monkeypatch: Any) -> None:
    fake = _install_playwright(monkeypatch)
    driver = PlaywrightDriver(FakeClock(), SeqIdGenerator())
    options = BrowserOptions(
        proxy={"server": "http://proxy.local:8080", "bypass": "127.0.0.1,localhost"},
        http_credentials={
            "origin": "https://app.example",
            "username": "u",
            "password": "p",
            "send": "always",
        },
        client_certificates=(
            {"origin": "https://app.example", "certPath": "c.pem", "keyPath": "k.pem"},
        ),
    )
    page = await driver.open_page(options)
    await driver.close()

    kwargs = fake.chromium.browser.context_kwargs
    assert kwargs["proxy"] == {"server": "http://proxy.local:8080", "bypass": "127.0.0.1,localhost"}
    assert kwargs["http_credentials"] == options.http_credentials
    assert kwargs["client_certificates"] == [dict(options.client_certificates[0])]
    assert page.url == "about:blank"
    # TLS verification is never disabled and no engine bypass flag is invented.
    assert "ignore_https_errors" not in kwargs
    assert "no_viewport" not in kwargs
    assert "tls_min_version" not in kwargs


async def test_driver_context_without_a_policy_has_only_the_baseline_kwargs(
    monkeypatch: Any,
) -> None:
    fake = _install_playwright(monkeypatch)
    driver = PlaywrightDriver(FakeClock(), SeqIdGenerator())
    await driver.open_page(BrowserOptions(headless=False, locale="de-DE", timezone="Europe/Berlin"))
    await driver.close()
    kwargs = fake.chromium.browser.context_kwargs
    assert kwargs == {
        "viewport": {"width": 1280, "height": 720},
        "locale": "de-DE",
        "timezone_id": "Europe/Berlin",
        # Explicit secure default: the engine default is true (ARCH §4.1).
        "accept_downloads": False,
    }
    assert fake.chromium.launch_kwargs == {"headless": False}


async def test_persistent_context_receives_the_same_transport_options(
    monkeypatch: Any, tmp_path: Path
) -> None:
    fake = _install_playwright(monkeypatch)
    driver = PlaywrightDriver(FakeClock(), SeqIdGenerator())
    options = BrowserOptions(
        persistent=True,
        user_data_dir=str(tmp_path / "profile"),
        proxy={"server": "socks5://proxy.local:1080"},
    )
    await driver.open_page(options)
    await driver.close()
    kwargs = fake.chromium.persistent_kwargs
    assert kwargs["proxy"] == {"server": "socks5://proxy.local:1080"}
    assert "ignore_https_errors" not in kwargs
    assert kwargs["locale"] == "en-US"


# --------------------------------------------------------------------------- policy
def test_context_projection_keeps_only_the_three_playwright_keys() -> None:
    plan = ApplyPlan(
        scope="browser_context",
        context_options={
            "proxy": {"server": "http://p:1"},
            "http_credentials": {"origin": "https://a.test"},
            "client_certificates": [{"origin": "https://a.test"}],
            "ignore_https_errors": True,
            "verify": False,
        },
        requires_new_context=True,
    )
    projected = context_options(plan)
    assert set(projected) == set(BROWSER_CONTEXT_OPTION_KEYS)
    assert "ignore_https_errors" not in projected
    assert "verify" not in projected


async def test_registry_applies_the_profile_plan_and_never_reuses_it() -> None:
    clock = FakeClock()
    driver = FakeBrowserDriver(FakePage())
    registry = SessionRegistry(driver, clock, SeqIdGenerator())

    def plan(profile_id: str) -> ApplyPlan:
        return ApplyPlan(
            scope="browser_context",
            context_options={
                "proxy": {"server": f"http://{profile_id}.proxy:8080"},
                "http_credentials": {"origin": "https://app.example", "username": profile_id},
            },
            requires_new_context=True,
        )

    registry.set_transport_options(plan)
    await registry.open(profile_id="alpha")
    assert driver.last_options is not None
    assert driver.last_options.proxy == {"server": "http://alpha.proxy:8080"}
    assert driver.last_options.http_credentials == {
        "origin": "https://app.example",
        "username": "alpha",
    }

    await registry.open(profile_id="beta")
    assert driver.last_options is not None
    assert driver.last_options.proxy == {"server": "http://beta.proxy:8080"}
    assert driver.last_options.http_credentials == {
        "origin": "https://app.example",
        "username": "beta",
    }


async def test_registry_without_a_plan_keeps_the_plain_options() -> None:
    driver = FakeBrowserDriver(FakePage())
    registry = SessionRegistry(driver, FakeClock(), SeqIdGenerator())
    await registry.open(profile_id="plain", context_mode="persistent", home_dir="/tmp/home")
    assert driver.last_options is not None
    assert driver.last_options.proxy is None
    assert driver.last_options.http_credentials is None
    assert driver.last_options.client_certificates == ()
    assert driver.last_options.persistent is True


# --------------------------------------------------------------------------- live
async def _app() -> tuple[App, FakeBrowserDriver]:
    clock = FakeClock()
    driver = FakeBrowserDriver(FakePage())
    app = await build_app(
        Config(real_io=False),
        driver=driver,
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    return app, driver


async def test_live_transport_is_deferred_then_applied_on_recreation() -> None:
    app, driver = await _app()
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])

        applied = app.transport.set_proxy(
            session_id,
            {
                "server": "http://proxy.corp:8080",
                "username": "u",
                "password": "proxy-secret",
            },
        )
        assert applied["apply"]["requires_new_context"] is True
        assert driver.last_options is not None
        assert driver.last_options.proxy is None  # the live context is untouched

        await app.sessions.suspend(session_id)
        await app.sessions.resume(session_id)
        assert driver.last_options is not None
        assert driver.last_options.proxy is not None
        assert driver.last_options.proxy["server"] == "http://proxy.corp:8080"
        assert driver.last_options.proxy["username"] == "u"
    finally:
        await app.close()


async def test_basic_auth_is_bound_to_one_exact_origin_at_context_creation() -> None:
    app, driver = await _app()
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open"})
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        app.transport.set_basic_auth(
            session_id,
            {
                "origin": "https://app.example",
                "username": "agent",
                "password": "basic-secret",
            },
        )
        await app.sessions.suspend(session_id)
        await app.sessions.resume(session_id)
        assert driver.last_options is not None
        credentials = driver.last_options.http_credentials
        assert credentials is not None
        assert credentials["origin"] == "https://app.example"
        assert app.transport.basic_auth_for(session_id, "https://app.example/private") is not None
        assert app.transport.basic_auth_for(session_id, "https://app.example.evil/") is None
    finally:
        await app.close()
