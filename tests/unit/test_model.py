"""T-010…T-023 model and identity."""

from __future__ import annotations

from pagehand.domain.identity import ElementDescriptor, element_id, is_generated_id, stability_for
from pagehand.domain.model import Attributes, Element, ElementState, PageModel, TextBlock, TextModel


def test_page_model_is_untrusted_and_versioned() -> None:
    model = PageModel(
        session_id="s_1",
        snapshot_id="snap_1",
        url="https://example.com",
        final_url="https://example.com",
        title="Example",
        text=TextModel(blocks=(TextBlock(id="tx_1", kind="heading", tag="h1", text="Hi"),)),
    )
    payload = model.to_dict()
    assert payload["schema_version"] == "0.1"
    assert payload["untrusted"] is True
    assert "heading: Hi" in model.text_summary()


def test_unavailable_text_is_typed() -> None:
    model = PageModel(
        session_id="s_1",
        snapshot_id="snap_1",
        url="https://example.com",
        final_url="https://example.com",
        text=TextModel(unavailable_reason="page_loading"),
    )
    assert model.text_summary() == "TEXT_UNAVAILABLE(page_loading)"


def test_element_actionability_is_a_domain_invariant() -> None:
    element = Element(
        id="el_1",
        ref=1,
        kind="button",
        role="button",
        tag="button",
        name="Go",
        text="Go",
        state=ElementState(visible=True, enabled=True),
        attributes=Attributes(),
    )
    assert element.is_actionable() is True
    disabled = Element(
        id="el_2",
        ref=2,
        kind="button",
        role="button",
        tag="button",
        name="Go",
        text="Go",
        state=ElementState(enabled=False),
        attributes=Attributes(),
    )
    assert disabled.is_actionable() is False


def test_element_id_is_deterministic() -> None:
    desc = ElementDescriptor(tag="button", anchor_kind="id", anchor_value="signup")
    assert element_id(desc) == element_id(desc)
    assert element_id(desc).startswith("el_")


def test_generated_ids_are_not_anchors() -> None:
    assert is_generated_id(":r12:") is True
    assert is_generated_id("ember123") is True
    assert is_generated_id("deadbeefdeadbeef") is True
    assert is_generated_id("signup") is False


def test_anchor_stability_ladder() -> None:
    assert stability_for("id") == "high"
    assert stability_for("aria-label") == "medium"
    assert stability_for("path") == "low"
