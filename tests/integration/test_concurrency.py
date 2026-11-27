"""T-243 — concurrent opens on one profile yield one writer."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, cast

from pagehand.composition import App, build_app
from pagehand.config import Autonomy, Config
from pagehand.domain.model import Attributes, Element, ElementState
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


async def test_parallel_open_same_profile_one_wins(app: App) -> None:
    first, second = await asyncio.gather(
        app.tools.dispatch("page_session", {"action": "open", "profile_id": "race"}),
        app.tools.dispatch("page_session", {"action": "open", "profile_id": "race"}),
    )
    results = [first, second]
    assert sum(1 for result in results if result.ok) == 1
    loser = next(result for result in results if not result.ok)
    assert loser.error is not None
    assert loser.error["code"] == "PROFILE_BUSY"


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
        attributes=Attributes(),
        selector="#go",
    )


class SlowClickPage(FakePage):
    """Yield after the claim so a second identical batch really races it."""

    async def click(
        self,
        selector: str,
        *,
        wait_for_navigation: bool = False,
        frame_id: str = "f0",
    ) -> Any:
        await asyncio.sleep(0)
        return await super().click(
            selector, wait_for_navigation=wait_for_navigation, frame_id=frame_id
        )


async def test_parallel_identical_page_act_clicks_once(tmp_path: Path) -> None:
    """M2-FIX5/ADR 0041: the same batch in flight twice issues exactly one click."""
    page = SlowClickPage(url="https://example.com/", elements=(_button(),))
    clock = FakeClock()
    app = await build_app(
        Config(
            real_io=False,
            autonomy=Autonomy.FULL,
            artifact_root=tmp_path / "a",
            upload_root=tmp_path / "u",
        ),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )
    try:
        opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": "act"})
        assert opened.data is not None
        session = str(opened.data["session"]["session_id"])
        args = {"session_id": session, "actions": [{"type": "click", "element_id": "el_go"}]}
        first, second = await asyncio.gather(
            app.tools.dispatch("page_act", dict(args)),
            app.tools.dispatch("page_act", dict(args)),
        )
        results = [first, second]
        assert sum(1 for result in results if result.ok) == 1
        loser = next(result for result in results if not result.ok)
        assert loser.error is not None
        assert loser.error["code"] == "ACTION_OUTCOME_UNKNOWN"
        details = loser.error["details"]
        assert details["dispatched"] is True
        assert details["safe_to_retry_action"] is False
        assert str(details["dispatch_id"]).startswith("d_")
        assert cast(FakeBrowserDriver, app.driver).page.actions == ["click:#go"]
        assert app.dispatch.pending() == 0
    finally:
        await app.close()
