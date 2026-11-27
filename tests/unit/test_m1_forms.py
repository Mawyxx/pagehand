"""T-010…T-016 — form binding, typing, constraints, options, hidden policy."""

from __future__ import annotations

import pytest

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.forms import (
    build_forms,
    check_field_value,
    field_from_element,
    is_fillable,
    normalize_field_type,
)
from pagehand.domain.model import (
    Attributes,
    Bindings,
    Constraints,
    Element,
    ElementAction,
    ElementState,
    FormDescriptor,
    Option,
    Value,
)


def _element(
    element_id: str,
    *,
    tag: str = "input",
    type_attr: str = "text",
    name: str = "field",
    form_id: str = "f_1",
    state: ElementState | None = None,
    value: str = "",
    options: tuple[Option, ...] = (),
) -> Element:
    return Element(
        id=element_id,
        ref=1,
        kind="input",
        role="textbox",
        tag=tag,
        name=name,
        text="",
        state=state or ElementState(),
        attributes=Attributes(name=name, type=type_attr, form=form_id),
        value=Value(present=True, current=value),
        constraints=Constraints(required=True, min_length=2),
        options=options,
        bindings=Bindings(form_id=form_id, field_name=name),
        actions=(ElementAction(op="fill"),),
        selector=f"#{element_id}",
    )


def test_field_typing() -> None:
    assert normalize_field_type("input", "email") == "email"
    assert normalize_field_type("input", "checkbox") == "checkbox"
    assert normalize_field_type("textarea", None) == "textarea"
    assert normalize_field_type("select", None) == "select"
    assert normalize_field_type("input", "bogus") == "text"


def test_field_from_element_keeps_constraints_and_options() -> None:
    element = _element(
        "el_select",
        tag="select",
        name="course",
        options=(Option(value="m", label="Math"),),
    )
    field = field_from_element(element)
    assert field.type == "select"
    assert field.options[0].label == "Math"
    assert field.constraints.required is True


def test_build_forms_groups_by_form_id() -> None:
    email = _element("el_email", type_attr="email", name="email")
    password = _element("el_password", type_attr="password", name="password")
    submit = Element(
        id="el_submit",
        ref=4,
        kind="submit",
        role="button",
        tag="button",
        name="Submit",
        text="Submit",
        state=ElementState(),
        attributes=Attributes(type="submit", form="f_1"),
        bindings=Bindings(form_id="f_1"),
        actions=(ElementAction(op="submit", form_id="f_1"),),
        selector="#submit",
    )
    forms = build_forms(
        (email, password, submit),
        (
            FormDescriptor(
                key="f_1",
                id="f_1",
                name="signup",
                action="/register",
                method="post",
                enctype="application/x-www-form-urlencoded",
            ),
        ),
    )
    assert len(forms) == 1
    form = forms[0]
    assert [field.name for field in form.fields] == ["email", "password"]
    assert form.submit == ("el_submit",)
    assert form.method == "POST"


def test_hidden_readonly_disabled_are_not_fillable() -> None:
    hidden = _element("el_hidden", state=ElementState(visible=False))
    readonly = _element("el_ro", state=ElementState(readonly=True))
    disabled = _element("el_dis", state=ElementState(enabled=False))
    assert is_fillable(hidden) is False
    assert is_fillable(readonly) is False
    assert is_fillable(disabled) is False
    assert is_fillable(hidden, allow_hidden=True) is True


def test_constraint_validation_is_named() -> None:
    element = _element("el_email", type_attr="email", name="email")
    field = field_from_element(element)
    with pytest.raises(PageHandError) as exc:
        check_field_value(field, "a")
    assert exc.value.code is ErrorCode.FORM_INVALID
    check_field_value(field, "ab")
