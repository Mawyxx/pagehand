"""Optional real-browser smoke test; enable with PAGEHAND_BROWSER_SMOKE=1."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote

import pytest

from pagehand.adapters.extractor.js import PlaywrightExtractor
from pagehand.adapters.playwright.driver import PlaywrightDriver
from pagehand.adapters.system.clock import SystemClock
from pagehand.adapters.system.ids import SystemIdGenerator
from pagehand.composition import build_app
from pagehand.config import Config, Toolset
from pagehand.domain.readiness import WaitPolicy
from pagehand.ports.browser import BrowserOptions
from tests.fakes.keys import FakeKeyBackend
from tests.fixtures.server import FixtureServer

pytestmark = pytest.mark.skipif(
    os.environ.get("PAGEHAND_BROWSER_SMOKE") != "1",
    reason="set PAGEHAND_BROWSER_SMOKE=1 to run the real browser smoke test",
)


async def test_real_playwright_open_nav_read(tmp_path: Path) -> None:
    """Open/nav/read plus persistent localStorage + IndexedDB survive a close."""
    with FixtureServer() as server:
        driver = PlaywrightDriver(SystemClock(), SystemIdGenerator())
        app = await build_app(
            Config(
                real_io=True,
                egress_allow_private=True,
                context_mode="persistent",
                durable_profiles=True,
                persistent_root=tmp_path / "profiles",
                db_path=tmp_path / "pagehand.db",
                state_bundle_root=tmp_path / "state",
                artifact_root=tmp_path / "artifacts",
                upload_root=tmp_path / "uploads",
                secret_root=tmp_path / "secrets",
                key_root=tmp_path / "keys",
            ),
            driver=driver,
            extractor=PlaywrightExtractor(),
            key_backend=FakeKeyBackend(),
        )
        try:
            opened = await app.tools.dispatch(
                "page_session", {"action": "open", "profile_id": "smoke"}
            )
            assert opened.ok is True
            assert opened.data is not None
            session_id = str(opened.data["session"]["session_id"])
            navigated = await app.tools.dispatch(
                "page_nav",
                {
                    "action": "goto",
                    "session_id": session_id,
                    "url": f"{server.base_url}/static",
                },
            )
            assert navigated.ok is True, navigated.error
            read = await app.tools.dispatch("page_read", {"mode": "text", "session_id": session_id})
            assert read.ok is True
            assert read.data is not None
            assert "Hello fixture" in str(read.data["text"])

            page = app.sessions.get(session_id).page
            await page.evaluate("() => localStorage.setItem('persist-key', 'persist-value')")
            await page.evaluate_arg(
                "(arg) => new Promise((resolve, reject) => {"
                " const req = indexedDB.open('smoke-db', 1);"
                " req.onupgradeneeded = () => req.result.createObjectStore('items');"
                " req.onsuccess = () => { const db = req.result;"
                "  const tx = db.transaction('items', 'readwrite');"
                "  tx.objectStore('items').put(arg.value, arg.key);"
                "  tx.oncomplete = () => { db.close(); resolve(true); };"
                "  tx.onerror = () => reject(tx.error); };"
                " req.onerror = () => reject(req.error); })",
                {"key": "idb-key", "value": "idb-value"},
            )
            checkpoint = await app.tools.dispatch(
                "page_session", {"action": "checkpoint", "session_id": session_id}
            )
            assert checkpoint.ok is True, checkpoint.error
            closed = await app.tools.dispatch(
                "page_session", {"action": "close", "session_id": session_id}
            )
            assert closed.ok is True, closed.error

            reopened = await app.tools.dispatch(
                "page_session", {"action": "open", "profile_id": "smoke"}
            )
            assert reopened.ok is True, reopened.error
            assert reopened.data is not None
            second_id = str(reopened.data["session"]["session_id"])
            page = app.sessions.get(second_id).page
            if not page.url.startswith(server.base_url):
                navigated = await app.tools.dispatch(
                    "page_nav",
                    {
                        "action": "goto",
                        "session_id": second_id,
                        "url": f"{server.base_url}/static",
                    },
                )
                assert navigated.ok is True, navigated.error
            local = await page.evaluate("() => localStorage.getItem('persist-key')")
            assert local == "persist-value"
            names = await page.evaluate(
                "() => indexedDB.databases().then((dbs) => dbs.map((db) => db.name))"
            )
            assert "smoke-db" in names
            read_again = await app.tools.dispatch(
                "page_read", {"mode": "text", "session_id": second_id}
            )
            assert read_again.ok is True
        finally:
            await app.close()


async def test_real_fresh_blank_close_is_clean(tmp_path: Path) -> None:
    """A fresh session is about:blank; closing must not raise a SecurityError."""
    config = Config(
        real_io=True,
        durable_profiles=True,
        persistent_root=tmp_path / "profiles",
        db_path=tmp_path / "pagehand.db",
        state_bundle_root=tmp_path / "state",
        artifact_root=tmp_path / "artifacts",
        upload_root=tmp_path / "uploads",
        secret_root=tmp_path / "secrets",
        key_root=tmp_path / "keys",
    )
    app = await build_app(
        config,
        driver=PlaywrightDriver(SystemClock(), SystemIdGenerator()),
        extractor=PlaywrightExtractor(),
        key_backend=FakeKeyBackend(),
    )
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "blank"})
    assert opened.ok is True, opened.error
    assert opened.data is not None
    await app.close()  # must not raise the opaque-origin SecurityError

    second = await build_app(
        config,
        driver=PlaywrightDriver(SystemClock(), SystemIdGenerator()),
        extractor=PlaywrightExtractor(),
        key_backend=FakeKeyBackend(),
    )
    try:
        recovered = await second.tools.dispatch(
            "page_session", {"action": "recover", "profile_id": "blank"}
        )
        assert recovered.ok is True, recovered.error
        assert recovered.data is not None
        assert recovered.data["checkpoint_seq"] == 1
    finally:
        await second.close()


async def test_real_persistent_rotation_revokes_cookies(tmp_path: Path) -> None:
    """rotate_auth must wipe user_data_dir: a persistent cookie cannot survive."""
    with FixtureServer() as server:
        driver = PlaywrightDriver(SystemClock(), SystemIdGenerator())
        config = Config(
            real_io=True,
            egress_allow_private=True,
            context_mode="persistent",
            durable_profiles=True,
            persistent_root=tmp_path / "profiles",
            db_path=tmp_path / "pagehand.db",
            state_bundle_root=tmp_path / "state",
            artifact_root=tmp_path / "artifacts",
            upload_root=tmp_path / "uploads",
            secret_root=tmp_path / "secrets",
            key_root=tmp_path / "keys",
            toolset=Toolset.STATE,
        )
        app = await build_app(
            config,
            driver=driver,
            extractor=PlaywrightExtractor(),
            key_backend=FakeKeyBackend(),
        )
        try:
            opened = await app.tools.dispatch(
                "page_session", {"action": "open", "profile_id": "rotate-persist"}
            )
            assert opened.ok is True, opened.error
            assert opened.data is not None
            session_id = str(opened.data["session"]["session_id"])
            profile_id = str(opened.data["session"]["profile_id"])
            navigated = await app.tools.dispatch(
                "page_nav",
                {
                    "action": "goto",
                    "session_id": session_id,
                    "url": f"{server.base_url}/static",
                },
            )
            assert navigated.ok is True, navigated.error
            page = app.sessions.get(session_id).page
            await page.evaluate("() => { document.cookie = 'persist-auth=live; path=/'; }")
            assert any(cookie["name"] == "persist-auth" for cookie in await page.cookies())
            checkpoint = await app.tools.dispatch(
                "page_session", {"action": "checkpoint", "session_id": session_id}
            )
            assert checkpoint.ok is True, checkpoint.error
            closed = await app.tools.dispatch(
                "page_session", {"action": "close", "session_id": session_id}
            )
            assert closed.ok is True, closed.error
            home = config.persistent_root / profile_id
            assert home.is_dir()

            rotated = await app.tools.dispatch(
                "page_profile", {"action": "rotate_auth", "profile_id": profile_id}
            )
            assert rotated.ok is True, rotated.error
            assert rotated.data is not None
            assert rotated.data["persistent_home_cleared"] is True
            assert not home.exists()

            reopened = await app.tools.dispatch(
                "page_session", {"action": "open", "profile_id": profile_id}
            )
            assert reopened.ok is True, reopened.error
            assert reopened.data is not None
            second_id = str(reopened.data["session"]["session_id"])
            navigated = await app.tools.dispatch(
                "page_nav",
                {"action": "goto", "session_id": second_id, "url": f"{server.base_url}/static"},
            )
            assert navigated.ok is True, navigated.error
            fresh = app.sessions.get(second_id).page
            assert "persist-auth" not in str(await fresh.evaluate("() => document.cookie"))
        finally:
            await app.close()


async def test_real_playwright_frames_shadow_and_cdp() -> None:
    with FixtureServer() as server:
        driver = PlaywrightDriver(SystemClock(), SystemIdGenerator())
        app = await build_app(
            Config(real_io=True, egress_allow_private=True),
            driver=driver,
            extractor=PlaywrightExtractor(),
        )
        try:
            opened = await app.tools.dispatch(
                "page_session", {"action": "open", "profile_id": "frames"}
            )
            assert opened.ok is True
            assert opened.data is not None
            session_id = str(opened.data["session"]["session_id"])
            navigated = await app.tools.dispatch(
                "page_nav",
                {
                    "action": "goto",
                    "session_id": session_id,
                    "url": f"{server.base_url}/frames",
                },
            )
            assert navigated.ok is True, navigated.error
            read = await app.tools.dispatch(
                "page_read", {"mode": "snapshot", "session_id": session_id}
            )
            assert read.ok is True, read.error
            assert read.data is not None
            model = read.data["page"]
            shadow = [
                item for item in model["elements"] if item["attributes"]["id"] == "shadow-btn"
            ]
            assert shadow, "open shadow root element is missing"
            assert ">>" in str(shadow[0]["selector"])
            child = [
                item
                for item in model["elements"]
                if item["frame_id"] == "f0.1" and item["attributes"]["id"] == "child-btn"
            ]
            assert child, "child frame element is missing"
            assert model["counts"]["shadow_closed"] >= 1
            assert any("SHADOW_CLOSED" in item for item in model["warnings"])
            actions = await app.tools.dispatch(
                "page_act",
                {
                    "session_id": session_id,
                    "actions": [
                        {"type": "click", "element_id": shadow[0]["id"]},
                        {"type": "click", "element_id": child[0]["id"]},
                    ],
                },
            )
            assert actions.ok is True, actions.error
            assert actions.data is not None
            assert [item["status"] for item in actions.data["results"]] == ["ok", "ok"]
        finally:
            await app.close()


async def test_real_cross_origin_frame_is_contributed() -> None:
    with FixtureServer() as first, FixtureServer() as second:
        driver = PlaywrightDriver(SystemClock(), SystemIdGenerator())
        app = await build_app(
            Config(real_io=True, egress_allow_private=True),
            driver=driver,
            extractor=PlaywrightExtractor(),
        )
        try:
            opened = await app.tools.dispatch(
                "page_session", {"action": "open", "profile_id": "cross-frame"}
            )
            assert opened.ok is True
            assert opened.data is not None
            session_id = str(opened.data["session"]["session_id"])
            child_url = quote(f"{second.base_url}/frame-child", safe="")
            navigated = await app.tools.dispatch(
                "page_nav",
                {
                    "action": "goto",
                    "session_id": session_id,
                    "url": f"{first.base_url}/frames?child={child_url}",
                },
            )
            assert navigated.ok is True, navigated.error
            read = await app.tools.dispatch(
                "page_read", {"mode": "snapshot", "session_id": session_id}
            )
            assert read.ok is True, read.error
            assert read.data is not None
            model = read.data["page"]
            child_frame = next(
                frame for frame in model["frames"] if frame["url"].startswith(second.base_url)
            )
            assert child_frame["status"] == "ok"
            assert child_frame["id"] == "f0.1"
            assert any(
                item["frame_id"] == "f0.1" and item["attributes"]["id"] == "child-btn"
                for item in model["elements"]
            )
        finally:
            await app.close()


async def test_real_attribute_only_mutation_changes_revision() -> None:
    """A title/href/class/data-* mutation must invalidate the revision and cache."""
    html = (
        "<html><body><h1>Signature</h1>"
        '<a id="target" href="https://example.com/a" class="one" data-k="1">A</a>'
        "</body></html>"
    )
    url = "data:text/html," + quote(html)
    driver = PlaywrightDriver(SystemClock(), SystemIdGenerator())
    app = await build_app(
        Config(real_io=True, egress_allow_private=True),
        driver=driver,
        extractor=PlaywrightExtractor(),
    )
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "sig"})
        assert opened.ok is True
        assert opened.data is not None
        session_id = str(opened.data["session"]["session_id"])
        navigated = await app.tools.dispatch(
            "page_nav", {"action": "goto", "session_id": session_id, "url": url}
        )
        assert navigated.ok is True, navigated.error
        first = await app.tools.dispatch(
            "page_read", {"mode": "snapshot", "session_id": session_id}
        )
        assert first.ok is True, first.error
        assert first.data is not None
        revision = str(first.data["page_revision"])
        page = app.sessions.get(session_id).page
        await page.evaluate(
            "() => { const el = document.getElementById('target');"
            " el.setAttribute('class', 'two'); el.setAttribute('data-k', '2');"
            " el.setAttribute('href', 'https://example.com/b'); }"
        )
        second = await app.tools.dispatch(
            "page_read", {"mode": "snapshot", "session_id": session_id}
        )
        assert second.ok is True, second.error
        assert second.data is not None
        assert second.data["page_revision"] != revision
        assert second.data["cached"] is False
    finally:
        await app.close()


async def test_real_child_frame_mutation_changes_revision_and_rows() -> None:
    """A child-frame h1 mutation must change the revision and bypass the cache."""
    with FixtureServer() as server:
        driver = PlaywrightDriver(SystemClock(), SystemIdGenerator())
        app = await build_app(
            Config(real_io=True, egress_allow_private=True),
            driver=driver,
            extractor=PlaywrightExtractor(),
        )
        try:
            opened = await app.tools.dispatch(
                "page_session", {"action": "open", "profile_id": "frame-mutation"}
            )
            assert opened.data is not None
            session_id = str(opened.data["session"]["session_id"])
            navigated = await app.tools.dispatch(
                "page_nav",
                {"action": "goto", "session_id": session_id, "url": f"{server.base_url}/frames"},
            )
            assert navigated.ok is True, navigated.error
            schema = {
                "kind": "page",
                "root": "body",
                "frame_id": "f0.1",
                "fields": [{"name": "title", "selector": "h1"}],
            }
            first = await app.tools.dispatch(
                "page_extract", {"session_id": session_id, "schema": schema}
            )
            assert first.ok is True, first.error
            assert first.data is not None
            assert first.data["cached"] is False
            first_revision = str(first.data["page_revision"])
            assert first.data["rows"][0]["values"]["title"] == "Child frame"

            page = app.sessions.get(session_id).page
            child = next(frame for frame in page._page.frames if frame is not page._page.main_frame)
            await child.evaluate(
                "() => { document.querySelector('h1').textContent = 'Mutated frame'; }"
            )
            second = await app.tools.dispatch(
                "page_extract", {"session_id": session_id, "schema": schema}
            )
            assert second.ok is True, second.error
            assert second.data is not None
            assert second.data["cached"] is False
            assert second.data["page_revision"] != first_revision
            assert second.data["rows"][0]["values"]["title"] == "Mutated frame"
        finally:
            await app.close()


async def test_real_child_frame_recaptcha_blocks_page_act() -> None:
    """A cross-origin/same-origin child frame URL is auth evidence, not just parent text."""
    with FixtureServer() as server:
        html = (
            "<html><body><h1>Benign</h1>"
            f'<iframe src="{server.base_url}/recaptcha/anchor"></iframe>'
            '<button id="go">Go</button></body></html>'
        )
        url = "data:text/html," + quote(html)
        driver = PlaywrightDriver(SystemClock(), SystemIdGenerator())
        app = await build_app(
            Config(real_io=True, egress_allow_private=True),
            driver=driver,
            extractor=PlaywrightExtractor(),
        )
        try:
            opened = await app.tools.dispatch(
                "page_session", {"action": "open", "profile_id": "recaptcha-frame"}
            )
            assert opened.data is not None
            session_id = str(opened.data["session"]["session_id"])
            navigated = await app.tools.dispatch(
                "page_nav", {"action": "goto", "session_id": session_id, "url": url}
            )
            assert navigated.ok is True, navigated.error
            acted = await app.tools.dispatch(
                "page_act",
                {"session_id": session_id, "actions": [{"type": "press", "key": "Tab"}]},
            )
            assert acted.ok is False
            assert acted.error is not None
            assert acted.error["code"] == "AUTH_REQUIRED"
        finally:
            await app.close()


async def test_real_cdp_fallback_clicks_inside_closed_shadow_root() -> None:
    with FixtureServer() as server:
        driver = PlaywrightDriver(SystemClock(), SystemIdGenerator())
        page = await driver.open_page(BrowserOptions(cdp_fallback=True))
        try:
            await page.goto(f"{server.base_url}/frames", WaitPolicy.auto())
            await page.click("#closed-host >> #closed-btn")
            assert await page.title() == "closed-clicked"
        finally:
            await page.close()
            await driver.close()


async def test_real_ephemeral_localstorage_restores_on_reopen_and_goto(tmp_path: Path) -> None:
    """A closed ephemeral context restores localStorage on the first goto (T-403)."""
    config = Config(
        real_io=True,
        egress_allow_private=True,
        context_mode="ephemeral",
        durable_profiles=True,
        persistent_root=tmp_path / "profiles",
        db_path=tmp_path / "pagehand.db",
        state_bundle_root=tmp_path / "state",
        artifact_root=tmp_path / "artifacts",
        upload_root=tmp_path / "uploads",
        secret_root=tmp_path / "secrets",
        key_root=tmp_path / "keys",
    )
    with FixtureServer() as server:
        first = await build_app(
            config,
            driver=PlaywrightDriver(SystemClock(), SystemIdGenerator()),
            extractor=PlaywrightExtractor(),
            key_backend=FakeKeyBackend(),
        )
        try:
            opened = await first.tools.dispatch(
                "page_session", {"action": "open", "profile_id": "ephemeral-local"}
            )
            assert opened.ok is True, opened.error
            assert opened.data is not None
            session_id = str(opened.data["session"]["session_id"])
            navigated = await first.tools.dispatch(
                "page_nav",
                {"action": "goto", "session_id": session_id, "url": f"{server.base_url}/static"},
            )
            assert navigated.ok is True, navigated.error
            page = first.sessions.get(session_id).page
            await page.evaluate("() => localStorage.setItem('reopen-key', 'reopen-value')")
            checkpoint = await first.tools.dispatch(
                "page_session", {"action": "checkpoint", "session_id": session_id}
            )
            assert checkpoint.ok is True, checkpoint.error
            await first.tools.dispatch(
                "page_session", {"action": "close", "session_id": session_id}
            )
        finally:
            await first.close()

        second = await build_app(
            config,
            driver=PlaywrightDriver(SystemClock(), SystemIdGenerator()),
            extractor=PlaywrightExtractor(),
            key_backend=FakeKeyBackend(),
        )
        try:
            reopened = await second.tools.dispatch(
                "page_session", {"action": "open", "profile_id": "ephemeral-local"}
            )
            assert reopened.ok is True, reopened.error
            assert reopened.data is not None
            second_id = str(reopened.data["session"]["session_id"])
            page = second.sessions.get(second_id).page
            navigated = await second.tools.dispatch(
                "page_nav",
                {"action": "goto", "session_id": second_id, "url": f"{server.base_url}/static"},
            )
            assert navigated.ok is True, navigated.error
            local = await page.evaluate("() => localStorage.getItem('reopen-key')")
            assert local == "reopen-value"
        finally:
            await second.close()
