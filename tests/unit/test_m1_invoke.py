"""T-014…T-022 — semantic invoke planner: submit, fields, validation, hidden policy."""

from __future__ import annotations

import pytest

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.invoke import plan
from pagehand.domain.model import (
    Attributes,
    Bindings,
    Constraints,
    Element,
    ElementAction,
    ElementState,
    Field,
    Form,
)


def _submit() -> Element:
    return Element(
        id="el_submit",
        ref=3,
        kind="submit",
        role="button",
        tag="button",
        name="Create",
        text="Create",
        state=ElementState(),
        attributes=Attributes(type="submit", form="f_1"),
        bindings=Bindings(form_id="f_1"),
        actions=(ElementAction(op="submit", form_id="f_1"),),
        selector="#submit",
    )


def _form() -> Form:
    return Form(
        id="f_1",
        name="signup",
        action="/register",
        method="POST",
        enctype="application/x-www-form-urlencoded",
        fields=(
            Field(
                element_id="el_email",
                name="email",
                type="email",
                required=True,
                constraints=Constraints(required=True, min_length=3),
            ),
            Field(
                element_id="el_password",
                name="password",
                type="password",
                required=True,
                constraints=Constraints(required=True, min_length=8),
            ),
        ),
        submit=("el_submit",),
    )


def test_plan_submit_fills_then_submits() -> None:
    result = plan(
        _submit(),
        _form(),
        {"email": "a@b.c", "password": "GoodPass123"},
    )
    assert result.operation == "submit"
    assert [step.op for step in result.steps] == ["fill", "fill", "submit"]
    assert result.steps[0].field == "email"


def test_unknown_field_is_rejected() -> None:
    with pytest.raises(PageHandError) as exc:
        plan(_submit(), _form(), {"email": "a@b.c", "password": "GoodPass123", "extra": "x"})
    assert exc.value.code is ErrorCode.FIELD_UNKNOWN


def test_missing_required_field_is_form_invalid() -> None:
    with pytest.raises(PageHandError) as exc:
        plan(_submit(), _form(), {"email": "a@b.c"})
    assert exc.value.code is ErrorCode.FORM_INVALID


def test_invalid_constraint_is_form_invalid() -> None:
    with pytest.raises(PageHandError) as exc:
        plan(_submit(), _form(), {"email": "a", "password": "GoodPass123"})
    assert exc.value.code is ErrorCode.FORM_INVALID


def test_hidden_field_is_rejected_unless_allowed() -> None:
    form = Form(
        id="f_1",
        name="signup",
        action="/register",
        method="POST",
        enctype="application/x-www-form-urlencoded",
        fields=(
            Field(
                element_id="el_hidden",
                name="csrf",
                type="hidden",
                hidden=True,
            ),
        ),
        submit=("el_submit",),
    )
    with pytest.raises(PageHandError) as exc:
        plan(_submit(), form, {"csrf": "x"})
    assert exc.value.code is ErrorCode.FIELD_HIDDEN
    allowed = plan(_submit(), form, {"csrf": "x"}, allow_hidden=True)
    assert allowed.operation == "submit"


def test_submit_without_form_is_not_bound() -> None:
    with pytest.raises(PageHandError) as exc:
        plan(_submit(), None, {})
    assert exc.value.code is ErrorCode.FORM_NOT_BOUND
