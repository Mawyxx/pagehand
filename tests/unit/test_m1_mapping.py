"""T-003 / T-010…T-013 / T-113 / T-115 — extractor mapping to the full model."""

from __future__ import annotations

from pagehand.adapters.extractor.mapping import build_element, build_elements


def _raw(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "tag": "input",
        "type": "text",
        "name": "email",
        "id": "email",
        "text": "",
        "path": "#email",
        "visible": True,
        "in_viewport": True,
    }
    base.update(overrides)
    return base


def test_ids_survive_dom_reorder() -> None:
    first = _raw(id="email", name="email")
    second = _raw(tag="button", type="submit", id="save", name="save", text="Save")
    forward = {item.attributes.id: item.id for item in build_elements([first, second], 10)}
    backward = {item.attributes.id: item.id for item in build_elements([second, first], 10)}
    assert forward == backward


def test_element_id_survives_reload() -> None:
    raw = _raw()
    assert build_element(raw, 1).id == build_element(raw, 1).id


def test_generated_id_falls_back_to_stable_anchor() -> None:
    element = build_element(_raw(id=":r12:", testid="signup", name="email"), 1)
    assert element.id.startswith("el_")
    assert element.stability == "high"
    assert element.attributes.testid == "signup"


def test_label_resolution_order_is_deterministic() -> None:
    element = build_element(
        _raw(label="Email address", aria_label="Aria email", placeholder="you@example.com"),
        1,
    )
    assert element.name == "Email address"
    aria_only = build_element(_raw(label="", aria_label="Aria email", placeholder="x"), 1)
    assert aria_only.name == "Aria email"
    placeholder_only = build_element(
        _raw(label="", aria_label="", name=None, placeholder="you@example.com"), 1
    )
    assert placeholder_only.name == "you@example.com"


def test_field_constraints_are_typed() -> None:
    element = build_element(
        _raw(
            type="text",
            required=True,
            pattern="[a-z]+",
            minlength="2",
            maxlength="10",
            min="1",
            max="9",
            step="1",
            accept=".pdf",
            multiple=True,
        ),
        1,
    )
    constraints = element.constraints
    assert constraints.required is True
    assert constraints.min_length == 2
    assert constraints.max_length == 10
    assert constraints.pattern == "[a-z]+"
    assert constraints.min == "1"
    assert constraints.max == "9"
    assert constraints.step == "1"
    assert constraints.accept == ".pdf"
    assert constraints.multiple is True


def test_select_and_radio_options_are_enumerated() -> None:
    select = build_element(
        _raw(
            tag="select",
            type=None,
            name="course",
            options=[
                {"value": "m", "label": "Math", "selected": True},
                {"value": "p", "label": "Physics", "disabled": True},
            ],
        ),
        1,
    )
    assert [(option.value, option.label) for option in select.options] == [
        ("m", "Math"),
        ("p", "Physics"),
    ]
    assert select.options[0].selected is True
    assert select.options[1].disabled is True


def test_structured_attributes_and_state_are_present() -> None:
    element = build_element(
        _raw(
            id="email",
            testid="signup-email",
            name="email",
            type="email",
            placeholder="you@example.com",
            autocomplete="email",
            form_key="f_1",
            readonly=True,
            disabled=True,
            checked=True,
            value="a@b.c",
        ),
        1,
    )
    attributes = element.attributes
    assert attributes.id == "email"
    assert attributes.testid == "signup-email"
    assert attributes.name == "email"
    assert attributes.type == "email"
    assert attributes.placeholder == "you@example.com"
    assert attributes.autocomplete == "email"
    assert attributes.form == "f_1"
    assert element.state.readonly is True
    assert element.state.enabled is False
    assert element.state.checked is True
    assert element.value.current == "a@b.c"


def test_password_value_is_masked() -> None:
    element = build_element(_raw(type="password", value="hunter2", masked=True), 1)
    assert element.value.masked is True
    assert element.value.current is None
    assert element.attributes.value is None


def test_form_binding_from_form_attribute_and_scope() -> None:
    element = build_element(_raw(form_key="signup"), 1)
    assert element.bindings.form_id == "signup"
    assert element.bindings.field_name == "email"
    assert element.attributes.form == "signup"
