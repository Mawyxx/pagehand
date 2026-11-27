"""T-030, T-031, T-032, T-113 — full attributes/state/value, text taxonomy, forms."""

from __future__ import annotations

from pagehand.domain.model import (
    Attributes,
    Constraints,
    Element,
    ElementAction,
    ElementState,
    Field,
    Form,
    FormValidation,
    Option,
    PageModel,
    TextBlock,
    TextModel,
    Value,
)


def test_full_element_dto() -> None:
    element = Element(
        id="el_1",
        ref=1,
        kind="input",
        role="textbox",
        tag="input",
        name="Email",
        text="",
        state=ElementState(required=True),
        attributes=Attributes(name="email", type="email"),
        value=Value(present=True, current="a@b.c"),
        constraints=Constraints(required=True, min_length=3),
        options=(Option(value="a", label="A"),),
        actions=(ElementAction(op="fill"),),
        stability="high",
    )
    assert element.value.current == "a@b.c"
    assert element.constraints.min_length == 3
    assert element.options[0].label == "A"
    assert element.id_stability == "high"


def test_text_taxonomy_and_levels() -> None:
    blocks = (
        TextBlock(id="tx_0", kind="heading", tag="h1", text="Title", level=1),
        TextBlock(id="tx_1", kind="paragraph", tag="p", text="Body"),
        TextBlock(id="tx_2", kind="cell", tag="td", text="Cell", rowspan=2, colspan=1),
        TextBlock(id="tx_3", kind="form_hint", tag="small", text="Hint"),
    )
    model = PageModel(
        session_id="s_1",
        snapshot_id="snap_1",
        url="https://example.com",
        final_url="https://example.com",
        text=TextModel(blocks=blocks, total_chars=20),
    )
    assert model.text.blocks[0].level == 1
    assert model.text.blocks[2].rowspan == 2
    assert model.text.blocks[3].kind == "form_hint"


def test_form_dto_contains_fields_and_targets() -> None:
    form = Form(
        id="f_1",
        name="signup",
        action="/register",
        method="POST",
        enctype="application/x-www-form-urlencoded",
        fields=(Field(element_id="el_email", name="email", type="email", required=True),),
        submit=("el_submit",),
        validation=FormValidation(native=True),
    )
    assert form.fields[0].name == "email"
    assert form.submit == ("el_submit",)
