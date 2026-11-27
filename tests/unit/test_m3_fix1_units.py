"""M3-FIX1 units — persistent context plumbing, origin-exact restore, key chain."""

from __future__ import annotations

from pathlib import Path

import pytest

from pagehand.adapters.crypto.backends import EncryptedFileBackend
from pagehand.adapters.crypto.keys import build_backend
from pagehand.adapters.playwright.driver import PlaywrightDriver
from pagehand.adapters.playwright.page_state import PageStateMixin
from pagehand.application.session import SessionRegistry
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.secret import origin_of_url
from pagehand.ports.browser import BrowserOptions
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator


class _FakeContext:
    def __init__(self) -> None:
        self.cookies: list[dict[str, object]] = []

    async def add_cookies(self, cookies: list[dict[str, object]]) -> None:
        self.cookies.extend(cookies)


class _FakeStatePage:
    def __init__(self, url: str) -> None:
        self.current = url
        self.context = _FakeContext()
        self.local: dict[str, dict[str, str]] = {}
        self.visited: list[str] = []

    async def goto(self, url: str, *, wait_until: str = "load") -> None:
        self.current = url
        self.visited.append(url)

    async def evaluate(self, script: str, arg: object = None) -> object:
        if isinstance(arg, dict):
            origin = origin_of_url(self.current)
            self.local.setdefault(origin, {}).update(
                {str(key): str(value) for key, value in arg.items()}
            )
        return None


class _Harness(PageStateMixin):
    def __init__(self, page: _FakeStatePage) -> None:
        self._page = page

    @property
    def url(self) -> str:
        return self._page.current


async def test_restore_localstorage_uses_exact_origin_and_restores_all_origins() -> None:
    page = _FakeStatePage("https://a.test/page")
    await _Harness(page).restore_state(
        {
            "cookies": [],
            "origins": [
                {"origin": "https://a.test", "localStorage": {"a": "1"}},
                {"origin": "https://b.test", "localStorage": {"b": "2"}},
            ],
        }
    )
    assert page.local["https://a.test"] == {"a": "1"}
    assert page.local["https://b.test"] == {"b": "2"}
    assert page.current.endswith("/page")
    assert page.visited == ["https://b.test", "https://a.test/page"]


async def test_restore_localstorage_does_not_match_a_prefix_origin() -> None:
    page = _FakeStatePage("https://a.test.evil/page")
    await _Harness(page).restore_state(
        {
            "cookies": [],
            "origins": [{"origin": "https://a.test", "localStorage": {"k": "leak"}}],
        },
        navigate=False,
    )
    assert "https://a.test.evil" not in page.local
    assert page.local == {}


async def test_registry_passes_the_profile_home_to_open_and_resume() -> None:
    driver = FakeBrowserDriver(FakePage(url="https://a.test/"))
    clock = FakeClock()
    registry = SessionRegistry(driver, clock, SeqIdGenerator())
    session = await registry.open(context_mode="persistent", home_dir="/tmp/p-home")
    assert driver.last_options is not None
    assert driver.last_options.persistent is True
    assert driver.last_options.user_data_dir == "/tmp/p-home"
    await registry.suspend(session.session_id)
    await registry.resume(session.session_id)
    assert driver.last_options is not None
    assert driver.last_options.persistent is True
    assert driver.last_options.user_data_dir == "/tmp/p-home"


def test_persistent_open_without_home_fails_closed() -> None:
    driver = PlaywrightDriver(FakeClock(), SeqIdGenerator())

    async def run() -> None:
        await driver._open_persistent(  # noqa: SLF001
            object(), BrowserOptions(persistent=True), viewport={}
        )

    import asyncio

    with pytest.raises(PageHandError) as exc:
        asyncio.run(run())
    assert exc.value.code is ErrorCode.CONFIG_INVALID


def test_keyring_pagehand_error_falls_back_to_encrypted_file(tmp_path: Path) -> None:
    import base64

    def denies(_service: str, _user: str) -> object:
        raise PageHandError(ErrorCode.KEYRING_UNAVAILABLE, "keyring locked")

    backend = build_backend(
        env={"PAGEHAND_MASTER_KEY": base64.urlsafe_b64encode(bytes(range(32))).decode()},
        key_root=tmp_path,
        get_password=denies,
    )
    assert backend.name == "encrypted_file"


def test_encrypted_file_short_or_low_entropy_env_key_fails_closed(tmp_path: Path) -> None:
    import base64

    with pytest.raises(PageHandError) as short:
        EncryptedFileBackend(tmp_path, {"PAGEHAND_MASTER_KEY": "c2hvcnQ="})
    assert short.value.code is ErrorCode.CONFIG_INVALID
    weak = base64.urlsafe_b64encode(b"a" * 32).decode()
    with pytest.raises(PageHandError) as entropy:
        EncryptedFileBackend(tmp_path, {"PAGEHAND_MASTER_KEY": weak})
    assert entropy.value.code is ErrorCode.CONFIG_INVALID
