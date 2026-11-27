"""M2-FIX4 — auth evidence is re-checked; mid-batch challenges abort (A41/A65)."""

from __future__ import annotations

from pathlib import Path

import pytest

from pagehand.composition import App, build_app
from pagehand.config import Autonomy, Config
from pagehand.domain.auth import detect_auth_challenge
from pagehand.domain.errors import ErrorCode
from pagehand.domain.model import (
    Attributes,
    Element,
    ElementState,
    Frame,
    PageModel,
    TextBlock,
)
from pagehand.ports.browser import FrameRaw
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


def _element(name: str = "Go", index: int = 0) -> Element:
    return Element(
        id=f"el_{index}",
        ref=index + 1,
        kind="button",
        role="button",
        tag="button",
        name=name,
        text=name,
        state=ElementState(),
        attributes=Attributes(),
        selector=f"#el_{index}",
    )


def _challenge() -> tuple[Element, TextBlock]:
    return (
        _element("CAPTCHA verification"),
        TextBlock(id="tx_c", kind="paragraph", tag="p", text="Please complete the CAPTCHA"),
    )


def _benign() -> tuple[tuple[Element, ...], tuple[TextBlock, ...]]:
    return (
        (_element("One", 0), _element("Two", 1)),
        (TextBlock(id="tx_0", kind="heading", tag="h1", text="Welcome"),),
    )


class ChallengeOnClickPage(FakePage):
    """First click raises a challenge; the second action must not dispatch."""

    async def click(
        self,
        selector: str,
        *,
        wait_for_navigation: bool = False,
        frame_id: str = "f0",
    ) -> object:
        navigation = await super().click(
            selector, wait_for_navigation=wait_for_navigation, frame_id=frame_id
        )
        element, block = _challenge()
        self.elements = (element,)
        self.text_blocks = (block,)
        return navigation


async def _app(tmp_path: Path, page: FakePage, autonomy: Autonomy = Autonomy.FULL) -> App:
    clock = FakeClock()
    return await build_app(
        Config(
            real_io=False,
            autonomy=autonomy,
            artifact_root=tmp_path / "a",
            upload_root=tmp_path / "u",
        ),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app: App, profile: str = "default") -> str:
    opened = await app.tools.dispatch("page_session", {"action": "open", "profile_id": profile})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def test_task_resume_challenge_aborts_remaining_items(tmp_path: Path) -> None:
    elements, blocks = _benign()
    page = ChallengeOnClickPage(url="https://example.com/", elements=elements, text_blocks=blocks)
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        started = await app.tools.dispatch(
            "page_task", {"action": "start", "goal": "g", "session_id": session}
        )
        assert started.data is not None
        task_id = str(started.data["task"]["task_id"])
        resumed = await app.tools.dispatch(
            "page_task",
            {
                "action": "resume",
                "session_id": session,
                "task_id": task_id,
                "items": [{}, {}],
                "step": {"type": "click", "element_id": "el_0"},
            },
        )
        assert resumed.ok is False
        assert resumed.error is not None
        assert resumed.error["code"] == ErrorCode.AUTH_REQUIRED
        assert page.actions == ["click:#el_0"]
        assert app.dispatch.pending() == 0
    finally:
        await app.close()


async def test_extract_action_that_raises_a_challenge_blocks_extraction(
    tmp_path: Path,
) -> None:
    elements, blocks = _benign()
    page = ChallengeOnClickPage(url="https://example.com/", elements=elements, text_blocks=blocks)
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        schema = {
            "kind": "list",
            "root": "body",
            "row": "h1",
            "fields": [{"name": "title", "selector": "h1"}],
        }
        extracted = await app.tools.dispatch(
            "page_extract",
            {
                "session_id": session,
                "schema": schema,
                "action": {"type": "click", "element_id": "el_0"},
            },
        )
        assert extracted.ok is True, extracted.error
        assert extracted.data is not None
        # The click did happen; a bare AUTH_REQUIRED would hide its dispatch_id
        # and invite a duplicate click (M2-FIX5/ADR 0041).
        assert extracted.data["partial"] is True
        assert extracted.data["dispatched"] is True
        assert extracted.data["safe_to_retry_action"] is False
        assert extracted.data["blocked"] == ErrorCode.AUTH_REQUIRED
        assert extracted.data["extracted"] is None
        assert str(extracted.data["dispatch_id"]).startswith("d_")
        assert page.actions == ["click:#el_0"]
    finally:
        await app.close()


async def test_stale_benign_model_is_not_auth_evidence(tmp_path: Path) -> None:
    elements, blocks = _benign()
    page = FakePage(url="https://example.com/", elements=elements, text_blocks=blocks)
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        benign = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session})
        assert benign.ok is True, benign.error

        element, block = _challenge()
        page.elements = (element,)
        page.text_blocks = (block,)

        acted = await app.tools.dispatch(
            "page_act",
            {"session_id": session, "actions": [{"type": "click", "element_id": "el_0"}]},
        )
        assert acted.ok is False
        assert acted.error is not None
        assert acted.error["code"] == ErrorCode.AUTH_REQUIRED
        assert page.actions == []
    finally:
        await app.close()


async def test_mid_batch_challenge_aborts_remaining_actions(tmp_path: Path) -> None:
    elements, blocks = _benign()
    page = ChallengeOnClickPage(url="https://example.com/", elements=elements, text_blocks=blocks)
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        acted = await app.tools.dispatch(
            "page_act",
            {
                "session_id": session,
                "actions": [
                    {"type": "click", "element_id": "el_0"},
                    {"type": "click", "element_id": "el_1"},
                ],
            },
        )
        assert acted.ok is True, acted.error
        assert acted.data is not None
        # M2-FIX5/ADR 0041: a stopped-after-dispatch batch keeps its partial
        # truth and dispatch_id instead of collapsing into a bare error.
        assert acted.data["dispatched"] is True
        assert acted.data["safe_to_retry_action"] is False
        assert acted.data["partial"] is True
        assert acted.data["stop_reason"] == "auth_required"
        assert str(acted.data["dispatch_id"]).startswith("d_")
        entries = acted.data["results"]
        assert isinstance(entries, list)
        assert entries[0]["status"] == "ok"
        assert entries[0]["dispatched"] is True
        assert entries[1]["status"] == "error"
        assert entries[1]["code"] == ErrorCode.AUTH_REQUIRED
        assert entries[1]["dispatched"] is False
        assert entries[1]["outcome_unknown"] is False
        assert page.actions == ["click:#el_0"]
    finally:
        await app.close()


async def test_child_frame_recaptcha_blocks_page_act(tmp_path: Path) -> None:
    elements, blocks = _benign()
    page = FakePage(
        url="https://example.com/",
        elements=elements,
        text_blocks=blocks,
        frames_raw=(
            FrameRaw(
                frame_id="f0.1",
                url="https://www.google.com/recaptcha/api2/anchor",
                name="recaptcha",
                parent_id="f0",
            ),
        ),
    )
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        acted = await app.tools.dispatch(
            "page_act",
            {"session_id": session, "actions": [{"type": "click", "element_id": "el_0"}]},
        )
        assert acted.ok is False
        assert acted.error is not None
        assert acted.error["code"] == ErrorCode.AUTH_REQUIRED
        assert page.actions == []
    finally:
        await app.close()


@pytest.mark.parametrize(
    "attributes",
    (
        Attributes(title="Security check"),
        Attributes(alt="reCAPTCHA challenge"),
        Attributes(class_name="g-recaptcha"),
    ),
)
def test_title_alt_and_class_markers_are_detected(attributes: Attributes) -> None:
    model = PageModel(
        session_id="s",
        snapshot_id="snap",
        url="https://example.com/",
        final_url="https://example.com/",
        elements=(
            Element(
                id="el_0",
                ref=1,
                kind="button",
                role="button",
                tag="button",
                name="Continue",
                text="Continue",
                state=ElementState(),
                attributes=attributes,
            ),
        ),
    )
    assert detect_auth_challenge(model) is not None


def test_frame_url_marker_is_detected_without_parent_text() -> None:
    model = PageModel(
        session_id="s",
        snapshot_id="snap",
        url="https://example.com/",
        final_url="https://example.com/",
        frames=(Frame(id="f0.1", url="https://challenges.cloudflare.com/turnstile"),),
    )
    assert detect_auth_challenge(model) is not None


async def test_read_stays_ungated_but_collect_is_gated(tmp_path: Path) -> None:
    element, block = _challenge()
    page = FakePage(url="https://example.com/", elements=(element,), text_blocks=(block,))
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        # Decision (P3): page_read is the observation primitive the gate itself
        # uses; gating it would recurse and break T-209 idle-watch no-work.
        read = await app.tools.dispatch("page_read", {"mode": "text", "session_id": session})
        assert read.ok is True, read.error
        collected = await app.tools.dispatch(
            "page_collect",
            {"session_id": session, "schema": {"kind": "page"}},
        )
        assert collected.ok is False and collected.error is not None
        assert collected.error["code"] == ErrorCode.AUTH_REQUIRED
    finally:
        await app.close()


async def test_foreach_challenge_aborts_remaining_items(tmp_path: Path) -> None:
    elements, blocks = _benign()
    page = ChallengeOnClickPage(url="https://example.com/", elements=elements, text_blocks=blocks)
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        started = await app.tools.dispatch(
            "page_task", {"action": "start", "goal": "g", "session_id": session}
        )
        assert started.data is not None
        task_id = str(started.data["task"]["task_id"])
        swept = await app.tools.dispatch(
            "page_foreach",
            {
                "session_id": session,
                "task_id": task_id,
                "items": [{}, {}],
                "step": {"type": "click", "element_id": "el_0"},
            },
        )
        assert swept.ok is False
        assert swept.error is not None
        assert swept.error["code"] == ErrorCode.AUTH_REQUIRED
        assert page.actions == ["click:#el_0"]
        assert app.dispatch.pending() == 0
    finally:
        await app.close()


async def test_foreach_job_fails_with_auth_required(tmp_path: Path) -> None:
    elements, blocks = _benign()
    page = ChallengeOnClickPage(url="https://example.com/", elements=elements, text_blocks=blocks)
    app = await _app(tmp_path, page)
    try:
        session = await _open(app)
        task = await app.tasks.handle("start", {"goal": "g", "session_id": session})
        task_id = str(task["task"]["task_id"])
        job = await app.jobs.handle(
            "start",
            {
                "kind": "foreach",
                "session_id": session,
                "params": {
                    "task_id": task_id,
                    "items": [{}, {}],
                    "step": {"type": "click", "element_id": "el_0"},
                },
            },
        )
        job_id = str(job["job"]["job_id"])
        await app.jobs.wait(job_id)
        final = await app.jobs.handle("status", {"job_id": job_id, "session_id": session})
        assert final["job"]["status"] == "failed"
        assert final["job"]["error"] == ErrorCode.AUTH_REQUIRED.value
        assert page.actions == ["click:#el_0"]
    finally:
        await app.close()
