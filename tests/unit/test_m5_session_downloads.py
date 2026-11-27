"""M5-D2 — session wiring for downloads: id-before-open, staging layout, binder.

Covers the application seam only: the session id is allocated before the engine
opens, the staging path reaches ``BrowserOptions`` only for a persistent context
and only when the injected layout returns one, the epoch increments on resume,
the download binder runs after network/routes, and the awaited close hooks can
never turn a successful close into a failure. No browser and no filesystem jail.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pagehand.adapters.playwright import driver as driver_module
from pagehand.application.session import Session, SessionRegistry
from pagehand.domain.checkpoint import SessionPhase
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.ports.browser import BrowserOptions
from tests.fakes.browser import FakePage
from tests.fakes.clock import FakeClock, SeqIdGenerator


class _Ids(SeqIdGenerator):
    """Records the order of id allocation (session must precede tab)."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[str] = []

    def session(self) -> str:
        self.calls.append("session")
        return super().session()

    def tab(self) -> str:
        self.calls.append("tab")
        return super().tab()


class _Driver:
    def __init__(self, page: FakePage | None = None, ids: _Ids | None = None) -> None:
        self.page = page or FakePage()
        self.ids = ids
        self.options: list[BrowserOptions] = []
        self.fail = False
        self.ids_seen: list[list[str]] = []

    async def open_page(self, options: BrowserOptions) -> FakePage:
        self.options.append(options)
        if self.ids is not None:
            # Snapshot the allocation log at the exact moment the engine opens.
            self.ids_seen.append(list(self.ids.calls))
        if self.fail:
            raise PageHandError(ErrorCode.BROWSER_UNAVAILABLE, "engine refused")
        return self.page

    async def close(self) -> None:
        return None


class _Layout:
    """Injected staging seam double: records the profile id, never the jail key."""

    def __init__(self, path: str = "") -> None:
        self.path = path
        self.prepared: list[tuple[str, str, int]] = []
        self.released: list[tuple[str, str]] = []

    def prepare(self, profile_id: str, session_id: str, epoch: int) -> str:
        self.prepared.append((profile_id, session_id, epoch))
        return self.path

    def release(self, profile_id: str, session_id: str) -> None:
        self.released.append((profile_id, session_id))


def _registry(driver: _Driver, ids: _Ids | None = None) -> SessionRegistry:
    return SessionRegistry(driver, FakeClock(), ids or _Ids())


async def test_session_id_is_allocated_before_the_engine_opens() -> None:
    ids = _Ids()
    driver = _Driver(ids=ids)
    layout = _Layout()
    registry = _registry(driver, ids)
    registry.set_download_layout(layout.prepare, layout.release)

    session = await registry.open(
        profile_id="alpha", context_mode="persistent", home_dir="C:/profile"
    )

    # The id exists before the engine opens (and before the tab is allocated).
    assert driver.ids_seen == [["session"]]
    assert session.session_id == "s_1"
    assert ids.calls == ["session", "tab"]
    assert layout.prepared == [("alpha", "s_1", 0)]
    await registry.close(session.session_id)


async def test_downloads_path_is_persistent_only_and_requires_a_layout_value() -> None:
    driver = _Driver()
    layout = _Layout("C:/jail/.staging/s_1/0")
    registry = _registry(driver)
    registry.set_download_layout(layout.prepare, layout.release)

    ephemeral = await registry.open(profile_id="eph")
    assert driver.options[-1].downloads_path == ""
    assert driver.options[-1].accept_downloads is False
    assert layout.prepared == []
    await registry.close(ephemeral.session_id)

    persistent = await registry.open(
        profile_id="pers", context_mode="persistent", home_dir="C:/profile"
    )
    assert driver.options[-1].persistent is True
    assert driver.options[-1].downloads_path == "C:/jail/.staging/s_1/0"
    await registry.close(persistent.session_id)


async def test_an_empty_layout_value_never_sets_downloads_path() -> None:
    driver = _Driver()
    layout = _Layout("")
    registry = _registry(driver)
    registry.set_download_layout(layout.prepare, layout.release)

    session = await registry.open(
        profile_id="blank", context_mode="persistent", home_dir="C:/profile"
    )
    assert driver.options[-1].downloads_path == ""
    await registry.close(session.session_id)


async def test_resume_increments_the_epoch_and_releases_the_old_staging() -> None:
    driver = _Driver()
    layout = _Layout("C:/jail/staging")
    registry = _registry(driver)
    registry.set_download_layout(layout.prepare, layout.release)
    session = await registry.open(
        profile_id="res", context_mode="persistent", home_dir="C:/profile"
    )
    await registry.suspend(session.session_id)

    resumed = await registry.resume(session.session_id)

    assert resumed.download_epoch == 1
    # Suspend already released the old tree; resume releases again before the
    # new epoch so a resume without a prior suspend also cannot reuse it.
    assert layout.released == [("res", "s_1"), ("res", "s_1")]
    assert [epoch for _, _, epoch in layout.prepared] == [0, 1]
    assert driver.options[-1].downloads_path == "C:/jail/staging"
    await registry.close(session.session_id)


async def test_the_download_binder_runs_after_network_and_routes() -> None:
    driver = _Driver()
    registry = _registry(driver)
    order: list[str] = []

    async def bind(kind: str, session: Session) -> None:
        order.append(kind)

    registry.set_network_binder(lambda session: bind("network", session))
    registry.set_route_binder(lambda session: bind("routes", session))
    registry.set_download_binder(lambda session: bind("downloads", session))

    session = await registry.open(profile_id="order")
    await registry.suspend(session.session_id)
    await registry.resume(session.session_id)

    assert order == ["network", "routes", "downloads"] * 2
    await registry.close(session.session_id)


async def test_async_close_hooks_are_awaited_before_the_session_is_dropped() -> None:
    driver = _Driver()
    registry = _registry(driver)
    seen: list[tuple[str, bool]] = []

    async def hook(session_id: str) -> None:
        still_there = registry.peek(session_id)
        seen.append((session_id, still_there.page.closed))

    registry.add_async_close_hook(hook)
    session = await registry.open(profile_id="close-hook")
    closed = await registry.close(session.session_id)

    assert closed.phase() is SessionPhase.CLOSED
    assert seen == [("s_1", True)]
    assert registry.list() == []


async def test_a_failing_layout_release_is_counted_and_never_fails_the_close() -> None:
    driver = _Driver()
    registry = _registry(driver)

    def prepare(profile_id: str, session_id: str, epoch: int) -> str:
        return ""

    def release(profile_id: str, session_id: str) -> None:
        raise OSError("staging tree is busy")

    registry.set_download_layout(prepare, release)
    session = await registry.open(
        profile_id="rel", context_mode="persistent", home_dir="C:/profile"
    )

    closed = await registry.close(session.session_id)

    assert closed.phase() is SessionPhase.CLOSED
    assert registry.release_failures == 1
    assert registry.list() == []


async def test_a_failing_close_hook_is_counted_and_never_fails_the_close() -> None:
    driver = _Driver()
    registry = _registry(driver)
    called: list[str] = []

    async def ok(session_id: str) -> None:
        called.append("ok")

    async def bad(session_id: str) -> None:
        called.append("bad")
        raise RuntimeError("staging release failed")

    registry.add_async_close_hook(ok)
    registry.add_async_close_hook(bad)
    session = await registry.open(profile_id="bad-hook")

    closed = await registry.close(session.session_id)

    assert closed.phase() is SessionPhase.CLOSED
    assert called == ["ok", "bad"]
    assert registry.release_failures == 1
    assert registry.list() == []


async def test_a_failing_suspend_hook_is_counted_and_never_fails_the_suspend() -> None:
    driver = _Driver()
    registry = _registry(driver)

    async def bad(session_id: str) -> None:
        raise RuntimeError("suspend finalizer failed")

    registry.add_async_suspend_hook(bad)
    session = await registry.open(profile_id="bad-suspend")

    suspended = await registry.suspend(session.session_id)

    assert suspended.phase() is SessionPhase.SUSPENDED
    assert registry.release_failures == 1
    await registry.close(session.session_id)


async def test_suspend_releases_staging_and_runs_the_suspend_finalizer() -> None:
    driver = _Driver()
    layout = _Layout("C:/jail/staging")
    registry = _registry(driver)
    registry.set_download_layout(layout.prepare, layout.release)
    suspended: list[str] = []
    closed: list[str] = []

    async def on_suspend(session_id: str) -> None:
        suspended.append(session_id)

    async def on_close(session_id: str) -> None:
        closed.append(session_id)

    registry.add_async_suspend_hook(on_suspend)
    registry.add_async_close_hook(on_close)
    session = await registry.open(
        profile_id="sus", context_mode="persistent", home_dir="C:/profile"
    )
    await registry.suspend(session.session_id)

    assert layout.released == [("sus", "s_1")]
    assert suspended == ["s_1"]
    assert closed == []  # only close runs the full release hook list
    assert session.phase() is SessionPhase.SUSPENDED
    await registry.close(session.session_id)
    assert closed == ["s_1"]


async def test_a_failed_open_releases_the_staging_it_prepared() -> None:
    driver = _Driver()
    driver.fail = True
    layout = _Layout("C:/jail/staging")
    registry = _registry(driver)
    registry.set_download_layout(layout.prepare, layout.release)

    with pytest.raises(PageHandError) as caught:
        await registry.open(profile_id="broken", context_mode="persistent", home_dir="C:/p")

    assert caught.value.code is ErrorCode.BROWSER_UNAVAILABLE
    assert layout.prepared == [("broken", "s_1", 0)]
    assert layout.released == [("broken", "s_1")]
    assert registry.list() == []


async def test_a_failed_bind_closes_the_page_and_registers_no_session() -> None:
    driver = _Driver()
    layout = _Layout("C:/jail/staging")
    registry = _registry(driver)
    registry.set_download_layout(layout.prepare, layout.release)

    async def refuse(session: Session) -> None:
        raise PageHandError(ErrorCode.DOWNLOAD_SAVE_FAILED, "bridge refused")

    registry.set_download_binder(refuse)
    released: list[str] = []
    registry.add_close_hook(released.append)
    finalized: list[str] = []

    async def finalize(session_id: str) -> None:
        finalized.append(session_id)

    registry.add_async_close_hook(finalize)

    with pytest.raises(PageHandError) as caught:
        await registry.open(profile_id="bind", context_mode="persistent", home_dir="C:/p")

    assert caught.value.code is ErrorCode.DOWNLOAD_SAVE_FAILED
    assert driver.page.closed is True
    assert layout.released == [("bind", "s_1")]
    assert released == ["s_1"] and finalized == ["s_1"]
    assert registry.list() == []


def test_context_kwargs_always_state_accept_downloads(tmp_path: Path) -> None:
    viewport = {"width": 800, "height": 600}
    off = driver_module._context_kwargs(BrowserOptions(), viewport)
    on = driver_module._context_kwargs(
        BrowserOptions(accept_downloads=True, downloads_path=str(tmp_path)), viewport
    )

    assert off["accept_downloads"] is False
    assert on["accept_downloads"] is True
    assert "downloads_path" not in off and "downloads_path" not in on


async def test_only_the_persistent_entry_point_receives_downloads_path(tmp_path: Path) -> None:
    driver = driver_module.PlaywrightDriver(FakeClock(), SeqIdGenerator())
    engine = _Engine()
    options = BrowserOptions(
        persistent=True,
        user_data_dir=str(tmp_path / "profile"),
        downloads_path=str(tmp_path / "staging"),
    )

    await driver._open_persistent(engine, options, viewport={"width": 10, "height": 10})

    assert engine.persistent_kwargs is not None
    assert engine.persistent_kwargs["downloads_path"] == str(tmp_path / "staging")
    assert engine.persistent_kwargs["accept_downloads"] is False


class _Context:
    def __init__(self) -> None:
        self.pages = [object()]


class _Engine:
    def __init__(self) -> None:
        self.persistent_kwargs: dict[str, object] | None = None

    async def launch_persistent_context(self, directory: str, **kwargs: object) -> _Context:
        self.persistent_kwargs = dict(kwargs)
        return _Context()
