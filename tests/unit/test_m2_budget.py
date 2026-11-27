"""T-398 — context budgets, deterministic degradation, never-drop truth."""

from __future__ import annotations

from pagehand.application.observe import ObservationProjector
from pagehand.composition import build_app
from pagehand.config import Config
from pagehand.domain.bounds import Bounds
from pagehand.domain.context_budget import (
    ContextBudget,
    clip_text,
    degrade,
    fit,
    measure,
    summary,
)
from pagehand.domain.model import (
    Attributes,
    ConsoleSummary,
    Element,
    ElementState,
    PageError,
    TextBlock,
    TextModel,
)
from tests.fakes.browser import FakeBrowserDriver, FakePage
from tests.fakes.clock import FakeClock, FakeSleeper
from tests.fakes.extractor import FakeExtractor


def _elements(count: int) -> tuple[Element, ...]:
    return tuple(
        Element(
            id=f"el_{index:04d}",
            ref=index,
            kind="button",
            role="button",
            tag="button",
            name=f"Button {index}",
            text=f"Button {index}",
            state=ElementState(),
            attributes=Attributes(id=f"b{index}"),
        )
        for index in range(count)
    )


def _blocks(count: int) -> tuple[TextBlock, ...]:
    return tuple(
        TextBlock(
            id=f"tx_{index:04d}",
            kind="heading" if index % 10 == 0 else "paragraph",
            tag="h2" if index % 10 == 0 else "p",
            text=f"Paragraph {index} " + "x" * 200,
            level=2,
            order=index,
        )
        for index in range(count)
    )


def _page(elements: int = 200, blocks: int = 100) -> FakePage:
    return FakePage(
        url="https://example.com/large",
        elements=_elements(elements),
        text_blocks=_blocks(blocks),
        console=ConsoleSummary(errors=1, warnings=2),
        page_errors=(PageError(message="TypeError: boom", url="https://example.com/large"),),
    )


async def _app(page: FakePage) -> object:
    clock = FakeClock()
    return await build_app(
        Config(real_io=False),
        driver=FakeBrowserDriver(page),
        extractor=FakeExtractor(),
        clock=clock,
        sleeper=FakeSleeper(clock),
    )


async def _open(app) -> str:  # type: ignore[no-untyped-def]
    opened = await app.tools.dispatch("page_session", {"action": "open"})
    assert opened.data is not None
    return str(opened.data["session"]["session_id"])


async def test_observe_is_compact_and_within_budget() -> None:
    """T-398: observe returns a situation, not a full model."""
    app = await _app(_page())
    try:
        session_id = await _open(app)
        read = await app.tools.dispatch("page_read", {"mode": "observe", "session_id": session_id})
        assert read.ok is True and read.data is not None
        data = read.data
        assert data["context_budget"] == 4096
        assert data["context_chars"] <= 4096
        assert len(data["text_summary"]) <= 4096
        assert len(data["key_elements"]) <= 50
        assert len(data["page"]["elements"]) <= 50
        assert data["page"]["text"]["blocks"] == [], "observe must not inline full text"
        assert data["revision"]["key"] == data["page_revision"]
        assert data["console"] == {"errors": 1, "warnings": 2}
        assert data["page_errors"][0]["message"] == "TypeError: boom"
        assert data["navigation"] is None
        assert isinstance(data["forms"], list)
        assert isinstance(data["suggested_actions"], list)
    finally:
        await app.close()


async def test_snapshot_is_bounded_with_a_continuation_cursor() -> None:
    """T-398: snapshot stays within 16k/300 and hands back a next cursor."""
    app = await _app(_page(elements=400, blocks=200))
    try:
        session_id = await _open(app)
        read = await app.tools.dispatch("page_read", {"mode": "snapshot", "session_id": session_id})
        assert read.ok is True and read.data is not None
        data = read.data
        assert data["context_budget"] == 16384
        assert data["context_chars"] <= 16384
        assert len(data["page"]["elements"]) <= 300
        assert data["elements_total"] == 400
        cursor = data["next_cursor"]
        assert isinstance(cursor, str) and cursor
        first_ids = {element["id"] for element in data["page"]["elements"]}
        following = await app.tools.dispatch(
            "page_read",
            {"mode": "snapshot", "session_id": session_id, "cursor": cursor},
        )
        assert following.ok is True and following.data is not None
        assert following.data["page_revision"] == data["page_revision"]
        second_ids = {element["id"] for element in following.data["page"]["elements"]}
        assert first_ids.isdisjoint(second_ids)
    finally:
        await app.close()


async def test_snapshot_cursor_from_another_revision_is_invalid() -> None:
    page = _page(elements=400)
    app = await _app(page)
    try:
        session_id = await _open(app)
        first = await app.tools.dispatch(
            "page_read", {"mode": "snapshot", "session_id": session_id}
        )
        assert first.data is not None
        cursor = str(first.data["next_cursor"])
        page.console = ConsoleSummary(errors=9)
        await app.tools.dispatch(
            "page_act",
            {"session_id": session_id, "actions": [{"type": "press", "key": "Tab"}]},
        )
        stale = await app.tools.dispatch(
            "page_read",
            {"mode": "snapshot", "session_id": session_id, "cursor": cursor},
        )
        assert stale.ok is False and stale.error is not None
        assert stale.error["code"] == "CURSOR_INVALID"
    finally:
        await app.close()


def test_fit_degrades_text_then_elements_deterministically() -> None:
    text = TextModel(
        blocks=(
            TextBlock(id="tx_1", kind="paragraph", tag="p", text="a" * 100),
            TextBlock(id="tx_2", kind="paragraph", tag="p", text="b" * 100),
            TextBlock(id="tx_3", kind="paragraph", tag="p", text="c" * 100),
        ),
        total_chars=300,
    )
    from pagehand.domain.model import PageModel

    model = PageModel(
        session_id="s",
        snapshot_id="snap",
        url="https://example.com",
        final_url="https://example.com",
        elements=_elements(5),
        text=text,
    )
    first = fit(model, ContextBudget(chars=150, elements=2))
    second = fit(model, ContextBudget(chars=150, elements=2))
    assert first == second, "degradation must be deterministic"
    assert first.text.total_chars <= 150
    assert len(first.elements) == 2
    assert first.degraded == ("text", "elements")
    assert len(first.text.blocks) == 2


def test_clip_text_and_summary_are_bounded_once() -> None:
    text = TextModel(
        blocks=(TextBlock(id="tx_1", kind="paragraph", tag="p", text="0123456789"),),
        total_chars=10,
    )
    clipped = clip_text(text, 4)
    assert clipped.total_chars == 4
    assert clipped.blocks[0].text == "0123"
    text_value, truncated = summary(clipped, 4)
    assert truncated is True and len(text_value) == 4
    unavailable = summary(TextModel(unavailable_reason="page_loading"), 10)
    assert unavailable == ("TEXT_UNAVAILABLE(page_loading)", False)


def test_optional_sections_drop_last_and_measure_is_canonical() -> None:
    assert measure({"b": 1, "a": 2}) == measure({"a": 2, "b": 1})
    payload: dict[str, object] = {
        "revision": "rev_1",
        "text": "y" * 100,
        "warnings": ["w"],
        "diff": {"added": []},
        "suggested_actions": [{"id": "el_1"}],
    }
    trimmed, dropped = degrade(payload, 80)
    assert "revision" in trimmed
    assert "warnings" in dropped
    assert "suggested_actions" in dropped
    assert measure(trimmed) <= 80 or "text" in trimmed


def test_truth_fields_survive_a_tiny_budget() -> None:
    projector = ObservationProjector(Bounds(observe_text_chars=300, observe_elements=2))
    from pagehand.domain.model import PageModel

    model = PageModel(
        session_id="s",
        snapshot_id="snap_1",
        url="https://example.com",
        final_url="https://example.com",
        elements=_elements(5),
        text=TextModel(
            blocks=(TextBlock(id="tx_1", kind="paragraph", tag="p", text="z" * 400),),
            total_chars=400,
        ),
        console=ConsoleSummary(errors=1),
        page_errors=(PageError(message="boom"),),
        page_revision="rev_truth",
        revision={"key": "rev_truth", "ordinal": 3},
    )
    payload = projector.compact(model)
    assert payload["page_revision"] == "rev_truth"
    assert payload["revision"] == {"key": "rev_truth", "ordinal": 3}
    assert payload["page_errors"] == [{"message": "boom", "url": "", "line": 0, "column": 0}]
    assert payload["console"] == {"errors": 1, "warnings": 0}
    assert payload["context_budget"] == 300
    assert len(payload["text_summary"]) <= 300
