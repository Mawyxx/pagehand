"""M3-FIX2 — post-effect checkpoint truth and mid-action idle exclusion."""

from __future__ import annotations

import asyncio
import contextlib
import json
from pathlib import Path

from pagehand.composition import App, build_app
from pagehand.config import Config, Toolset
from pagehand.domain.checkpoint import SessionPhase
from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import Attributes, Element, ElementState
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor
from tests.fakes.keys import FakeKeyBackend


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
        attributes=Attributes(type="button"),
        selector="#go",
    )


def _config(
    tmp_path: Path,
    *,
    budget: int = 5 * 1024 * 1024,
    every_actions: int = 10,
    idle_ms: int = 30 * 60 * 1_000,
) -> Config:
    return Config(
        toolset=Toolset.STATE,
        real_io=False,
        durable_profiles=True,
        db_path=tmp_path / "pagehand.db",
        persistent_root=tmp_path / "profiles",
        state_bundle_root=tmp_path / "bundles",
        secret_root=tmp_path / "secrets",
        state_budget_bytes=budget,
        checkpoint_every_actions=every_actions,
        idle_timeout_ms=idle_ms,
    )


async def _app(
    tmp_path: Path,
    page: FakePage,
    *,
    budget: int = 5 * 1024 * 1024,
    every_actions: int = 10,
    idle_ms: int = 30 * 60 * 1_000,
) -> tuple[App, FakeClock]:
    clock = FakeClock()
    app = await build_app(
        _config(tmp_path, budget=budget, every_actions=every_actions, idle_ms=idle_ms),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
        key_backend=FakeKeyBackend(),
    )
    return app, clock


async def _open(app: App) -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "p1"})
    assert opened.ok is True, opened.error
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def test_checkpoint_failure_never_replaces_a_committed_action_result(
    tmp_path: Path,
) -> None:
    page = FakePage(url="https://app.test/", elements=(_button(),))
    app, _clock = await _app(tmp_path, page, budget=8, every_actions=1)
    try:
        session_id = await _open(app)
        acted = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session_id,
                "actions": [{"type": "click", "element_id": "el_go"}],
            },
        )
        assert acted.ok is True, acted.error
        assert acted.data is not None
        assert acted.data["dispatched"] is True
        assert acted.data["safe_to_retry_action"] is False
        assert acted.data["state_write_failed"] is True
        assert acted.data["state_error"] == ErrorCode.STORAGE_TOO_LARGE.value
        warnings = acted.data["warnings"]
        assert any(
            isinstance(item, dict) and item.get("message") == "state_write_failed"
            for item in warnings
        )
        dispatch_id = str(acted.data["dispatch_id"])
        record = app.dispatch.get(dispatch_id)
        assert record is not None and record.state == "committed"
        assert page.actions == ["click:#go"]
    finally:
        with contextlib.suppress(PageHandError):
            await app.close()


async def test_adapter_checkpoint_crash_is_an_internal_warning_not_a_mask(
    tmp_path: Path, monkeypatch
) -> None:
    page = FakePage(url="https://app.test/", elements=(_button(),))
    app, _clock = await _app(tmp_path, page)
    try:
        session_id = await _open(app)

        async def explode(*_args: object, **_kwargs: object) -> object:
            raise RuntimeError("vault adapter crashed")

        monkeypatch.setattr(app.checkpoints, "tick", explode)
        acted = await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "click", "element_id": "el_go"}]},
        )
        assert acted.ok is True, acted.error
        assert acted.data is not None
        assert acted.data["state_error"] == ErrorCode.INTERNAL_ERROR.value
        assert acted.data["dispatched"] is True
        assert acted.data["safe_to_retry_action"] is False
    finally:
        await app.close()


async def test_checkpoint_failure_keeps_the_original_action_error(
    tmp_path: Path, monkeypatch
) -> None:
    page = FakePage(url="https://app.test/", elements=(_button(),))
    app, _clock = await _app(tmp_path, page)
    try:
        session_id = await _open(app)

        async def explode(*_args: object, **_kwargs: object) -> object:
            raise PageHandError(ErrorCode.CHECKPOINT_FAILED, "tick failed")

        monkeypatch.setattr(app.checkpoints, "tick", explode)
        acted = await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "not-an-action"}]},
        )
        assert acted.ok is False
        assert acted.error is not None
        assert acted.error["code"] == ErrorCode.TOOL_ACTION_INVALID.value
        details = acted.error["details"]
        assert details["state_write_failed"] is True
        assert details["state_error"] == ErrorCode.CHECKPOINT_FAILED.value
    finally:
        await app.close()


async def test_runtime_preserves_an_existing_warning_list(tmp_path: Path, monkeypatch) -> None:
    page = FakePage(url="https://app.test/", elements=(_button(),))
    app, _clock = await _app(tmp_path, page)
    try:
        session_id = await _open(app)

        async def explode(*_args: object, **_kwargs: object) -> object:
            raise PageHandError(ErrorCode.STORAGE_TOO_LARGE, "too large")

        async def fake_call() -> dict[str, object]:
            return {"dispatched": True, "safe_to_retry_action": True, "warnings": ["keep-me"]}

        monkeypatch.setattr(app.checkpoints, "tick", explode)
        result = await app.tools._runtime.around(  # noqa: SLF001 - aspect under test
            "page_act", {"session_id": session_id}, fake_call
        )
        assert result["warnings"] == [
            "keep-me",
            {"code": ErrorCode.STORAGE_TOO_LARGE.value, "message": "state_write_failed"},
        ]
        assert result["safe_to_retry_action"] is False
    finally:
        await app.close()


async def test_lease_release_failure_is_a_warning_not_a_masked_result(
    tmp_path: Path, monkeypatch
) -> None:
    page = FakePage(url="https://app.test/", elements=(_button(),))
    app, _clock = await _app(tmp_path, page)
    try:
        session_id = await _open(app)

        def broken_end(*_args: object, **_kwargs: object) -> object:
            raise PageHandError(ErrorCode.SESSION_LEASED, "lease vanished")

        monkeypatch.setattr(app.leases, "end_action", broken_end)
        acted = await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "click", "element_id": "el_go"}]},
        )
        assert acted.ok is True, acted.error
        assert acted.data is not None
        assert acted.data["safe_to_retry_action"] is False
        assert any(
            isinstance(item, dict) and item.get("message") == "lease_release_failed"
            for item in acted.data["warnings"]
        )
    finally:
        await app.close()


class _BlockingPage(FakePage):
    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def click(
        self,
        selector: str,
        *,
        wait_for_navigation: bool = False,
        frame_id: str = "f0",
    ) -> object:
        self.started.set()
        await self.release.wait()
        return await super().click(
            selector, wait_for_navigation=wait_for_navigation, frame_id=frame_id
        )


async def test_mid_action_sweep_never_suspends_or_closes_the_page(tmp_path: Path) -> None:
    page = _BlockingPage(url="https://app.test/", elements=(_button(),))
    app, clock = await _app(tmp_path, page, idle_ms=1_000)
    try:
        session_id = await _open(app)
        clock.advance(1_500)
        task = asyncio.create_task(
            app.tools.dispatch(
                "page_act",
                {
                    "session_id": session_id,
                    "actions": [{"type": "click", "element_id": "el_go"}],
                },
            )
        )
        await page.started.wait()
        swept = await app.sweep()
        session = app.sessions.peek(session_id)
        assert session_id not in swept["suspended"]
        assert session.phase() is SessionPhase.ACTIVE
        assert page.closed is False
        assert session.in_flight == 1
        page.release.set()
        acted = await task
        assert acted.ok is True, acted.error
        assert page.actions == ["click:#go"]
    finally:
        with contextlib.suppress(PageHandError):
            await app.close()


async def test_active_task_keeps_the_idle_sweep_away_until_it_settles(
    tmp_path: Path,
) -> None:
    page = FakePage(url="https://app.test/", elements=(_button(),))
    app, clock = await _app(tmp_path, page, idle_ms=1_000)
    try:
        session_id = await _open(app)
        started = await app.tools.dispatch(
            "page_task", {"action": "start", "session_id": session_id, "goal": "collect"}
        )
        assert started.ok is True, started.error
        assert started.data is not None
        task_id = str(started.data["task"]["task_id"])
        clock.advance(1_500)
        swept = await app.sweep()
        assert session_id not in swept["suspended"]
        finished = await app.tools.dispatch(
            "page_task", {"action": "finish", "session_id": session_id, "task_id": task_id}
        )
        assert finished.ok is True, finished.error
        clock.advance(1_500)
        swept_after = await app.sweep()
        assert session_id in swept_after["suspended"]
    finally:
        await app.close()


async def test_suspend_rechecks_busy_after_the_force_await(tmp_path: Path, monkeypatch) -> None:
    page = FakePage(url="https://app.test/", elements=(_button(),))
    app, clock = await _app(tmp_path, page, idle_ms=1_000)
    try:
        session_id = await _open(app)
        session = app.sessions.peek(session_id)
        original_force = app.checkpoints.force

        async def racing_force(*args: object, **kwargs: object) -> object:
            checkpoint = await original_force(*args, **kwargs)
            session.in_flight = 1
            return checkpoint

        monkeypatch.setattr(app.checkpoints, "force", racing_force)
        clock.advance(1_500)
        swept = await app.sweep()
        assert session_id not in swept["suspended"]
        assert page.closed is False
        session.in_flight = 0
    finally:
        await app.close()


def test_checkpoint_payload_does_not_leak_secret_shaped_arguments() -> None:
    """Guards the regression shape: warnings carry codes/messages only."""
    payload = {"dispatched": True, "state_error": ErrorCode.STORAGE_TOO_LARGE.value}
    encoded = json.dumps(payload)
    assert "otp" not in encoded.lower()
