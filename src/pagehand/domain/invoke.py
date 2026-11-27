"""Semantic invoke planner — forms, links and buttons (pure domain)."""

from __future__ import annotations

from dataclasses import dataclass, field

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.forms import check_field_value
from pagehand.domain.model import Element, Field, Form


@dataclass(frozen=True, slots=True)
class InvokeStep:
    op: str
    element_id: str | None = None
    field: str | None = None
    value: str | None = None


@dataclass(frozen=True, slots=True)
class InvokePlan:
    operation: str
    form_id: str | None
    steps: tuple[InvokeStep, ...] = ()
    executable: bool = True
    validation: dict[str, object] = field(default_factory=dict)


def plan(
    element: Element,
    form: Form | None,
    values: dict[str, str] | None = None,
    *,
    allow_extra: bool = False,
    allow_hidden: bool = False,
) -> InvokePlan:
    values = values or {}
    submit_op = any(action.op == "submit" for action in element.actions) or element.kind == "submit"
    if submit_op:
        if form is None:
            raise PageHandError(
                ErrorCode.FORM_NOT_BOUND,
                "submit element is not bound to a form",
                details={"element_id": element.id},
            )
        return _plan_submit(element, form, values, allow_extra, allow_hidden)
    if element.attributes.href:
        return InvokePlan(operation="navigate", form_id=None, steps=(InvokeStep(op="navigate"),))
    return InvokePlan(
        operation="click", form_id=None, steps=(InvokeStep(op="click", element_id=element.id),)
    )


def _plan_submit(
    element: Element,
    form: Form,
    values: dict[str, str],
    allow_extra: bool,
    allow_hidden: bool,
) -> InvokePlan:
    selected, seen = _select_fields(form, values, allow_extra)
    errors = _required_errors(form, seen)
    steps, field_errors = _field_steps(selected, allow_hidden)
    errors.extend(field_errors)
    if errors:
        raise PageHandError(
            ErrorCode.FORM_INVALID,
            "form validation failed",
            details={"fields": errors},
        )
    steps.append(InvokeStep(op="submit", element_id=element.id, field=None, value=None))
    return InvokePlan(
        operation="submit",
        form_id=form.id,
        steps=tuple(steps),
        executable=True,
        validation={"ok": True, "errors": []},
    )


def _select_fields(
    form: Form, values: dict[str, str], allow_extra: bool
) -> tuple[list[tuple[Field, str]], set[str]]:
    fields_by_name = {field.name: field for field in form.fields if field.name}
    fields_by_id = {field.element_id: field for field in form.fields}
    unknown: list[str] = []
    selected: list[tuple[Field, str]] = []
    seen: set[str] = set()
    for key, value in values.items():
        field = fields_by_name.get(key) or fields_by_id.get(key)
        if field is None:
            unknown.append(key)
            continue
        seen.add(field.element_id)
        selected.append((field, value))
    if unknown and not allow_extra:
        raise PageHandError(
            ErrorCode.FIELD_UNKNOWN,
            "unknown form fields",
            details={"fields": unknown},
        )
    return selected, seen


def _required_errors(form: Form, seen: set[str]) -> list[dict[str, object]]:
    return [
        {"field": field.name, "reason": "required"}
        for field in form.fields
        if field.required and field.element_id not in seen and not field.value.present
    ]


def _field_steps(
    selected: list[tuple[Field, str]], allow_hidden: bool
) -> tuple[list[InvokeStep], list[dict[str, object]]]:
    steps: list[InvokeStep] = []
    errors: list[dict[str, object]] = []
    for item, value in selected:
        if (item.hidden or item.readonly or item.disabled) and not allow_hidden:
            raise PageHandError(
                ErrorCode.FIELD_HIDDEN,
                "field is hidden, disabled or readonly",
                details={"field": item.name, "element_id": item.element_id},
            )
        try:
            check_field_value(item, value)
        except PageHandError as exc:
            errors.append(
                {"field": item.name, "reason": "invalid", "detail": exc.details.get("errors")}
            )
            continue
        steps.append(
            InvokeStep(op="fill", element_id=item.element_id, field=item.name, value=value)
        )
    return steps, errors
