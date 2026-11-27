"""T-033 / T-034 / T-035 — frames and shadow DOM are first-class in the model."""

from __future__ import annotations

from pagehand.adapters.extractor.mapping import (
    build_element,
    build_elements,
    build_form_descriptors,
)
from pagehand.adapters.extractor.text_mapping import build_text
from pagehand.domain.model import Counts, PageModel


def _raw(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "tag": "button",
        "id": "save",
        "name": "save",
        "text": "Save",
        "path": "#save",
        "visible": True,
        "in_viewport": True,
    }
    base.update(overrides)
    return base


def test_frame_id_is_part_of_element_identity() -> None:
    main = build_element(_raw(), 1, frame_id="f0")
    child = build_element(_raw(), 1, frame_id="f0.1")
    assert child.frame_id == "f0.1"
    assert child.id != main.id


def test_shadow_path_is_part_of_element_identity() -> None:
    light = build_element(_raw(), 1)
    shadow = build_element(_raw(shadow_path="#host"), 1)
    assert shadow.id != light.id
    assert shadow.frame_id == "f0"


def test_shadow_selector_survives_mapping() -> None:
    element = build_element(_raw(path="#host >> #save", shadow_path="#host"), 1)
    assert element.selector == "#host >> #save"


def test_occurrence_is_scoped_per_frame_and_anchor() -> None:
    first = build_elements([_raw(id="a"), _raw(id="b")], 10, "f0.1")
    second = build_elements([_raw(id="a"), _raw(id="b")], 10, "f0.2")
    assert [item.id for item in first] != [item.id for item in second]
    assert len({item.id for item in first + second}) == 4


def test_child_frame_form_keys_are_scoped() -> None:
    descriptors = build_form_descriptors([{"key": "f_1", "name": "signup"}], "f0.1")
    element = build_element(_raw(form_key="f_1"), 1, frame_id="f0.1")
    assert descriptors[0].key == "f0.1:f_1"
    assert element.bindings.form_id == "f0.1:f_1"


def test_main_frame_form_keys_stay_plain() -> None:
    descriptors = build_form_descriptors([{"key": "f_1"}], "f0")
    assert descriptors[0].key == "f_1"


def test_text_blocks_carry_frame_and_continue_ids() -> None:
    first = build_text([{"tag": "p", "text": "one"}], 100, frame_id="f0", start=0)
    second = build_text([{"tag": "p", "text": "two"}], 100, frame_id="f0.1", start=1)
    assert first.blocks[0].id == "tx_0000"
    assert second.blocks[0].id == "tx_0001"
    assert second.blocks[0].frame_id == "f0.1"


def test_page_model_exposes_counts_and_warnings() -> None:
    model = PageModel(
        session_id="s",
        snapshot_id="snap",
        url="https://example.com",
        final_url="https://example.com",
        counts=Counts(elements=2, text_blocks=1, frames=2, shadow_open=1, shadow_closed=1),
        warnings=("SHADOW_CLOSED 1 root(s) are not accessible",),
    )
    payload = model.to_dict()
    assert payload["counts"]["shadow_closed"] == 1
    assert "SHADOW_CLOSED" in payload["warnings"][0]
