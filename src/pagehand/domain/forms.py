"""Form binding, field typing and constraint validation (pure domain)."""

from __future__ import annotations

import re

from pagehand.domain.errors import ErrorCode, PageHandError
from pagehand.domain.model import (
    Constraints,
    Element,
    Field,
    Form,
    FormDescriptor,
    FormValidation,
    Option,
    Value,
)

_FIELD_TYPES = {
    "text",
    "email",
    "password",
    "search",
    "tel",
    "url",
    "number",
    "date",
    "time",
    "datetime-local",
    "month",
    "week",
    "color",
    "range",
    "file",
    "checkbox",
    "radio",
    "hidden",
    "submit",
    "reset",
    "button",
}


def normalize_field_type(tag: str, type_attr: str | None) -> str:
    if tag == "select":
        return "select"
    if tag == "textarea":
        return "textarea"
    if tag == "button":
        candidate = (type_attr or "submit").lower()
        return candidate if candidate in _FIELD_TYPES else "submit"
    if tag == "input":
        candidate = (type_attr or "text").lower()
        return candidate if candidate in _FIELD_TYPES else "text"
    return "text"


def _control_role(element: Element) -> str:
    field_type = normalize_field_type(element.tag, element.attributes.type)
    if field_type == "reset":
        return "reset"
    if field_type == "submit":
        return "submit"
    if field_type == "button":
        return "ignore" if element.tag == "button" else "submit"
    return "field"


def field_from_element(element: Element) -> Field:
    return Field(
        element_id=element.id,
        name=element.attributes.name,
        type=normalize_field_type(element.tag, element.attributes.type),
        required=element.constraints.required,
        value=element.value,
        constraints=element.constraints,
        options=element.options,
        hidden=not element.state.visible,
        readonly=element.state.readonly,
        disabled=not element.state.enabled,
    )


def build_forms(
    elements: tuple[Element, ...],
    descriptors: tuple[FormDescriptor, ...],
) -> tuple[Form, ...]:
    forms: list[Form] = []
    for descriptor in descriptors:
        fields: list[Field] = []
        submit: list[str] = []
        reset: list[str] = []
        for element in elements:
            if element.bindings.form_id != descriptor.key:
                continue
            role = _control_role(element)
            if role == "submit":
                submit.append(element.id)
            elif role == "reset":
                reset.append(element.id)
            elif role == "field":
                fields.append(field_from_element(element))
        forms.append(
            Form(
                id=descriptor.key,
                name=descriptor.name,
                action=descriptor.action,
                method=(descriptor.method or "GET").upper(),
                enctype=descriptor.enctype or "application/x-www-form-urlencoded",
                fields=tuple(fields),
                submit=tuple(submit),
                reset=tuple(reset),
                validation=FormValidation(native=True, novalidate=descriptor.novalidate),
            )
        )
    return tuple(forms)


def is_fillable(element: Element, *, allow_hidden: bool = False) -> bool:
    if element.state.readonly or not element.state.enabled:
        return False
    return allow_hidden or element.state.visible


def validate_constraints(field: Field, value: str) -> list[str]:
    constraints = field.constraints
    errors: list[str] = []
    for name, failed in (
        ("required", _is_required(constraints, value)),
        ("min_length", _is_min_length(constraints, value)),
        ("max_length", _is_max_length(constraints, value)),
        ("min", _is_min(constraints, value)),
        ("max", _is_max(constraints, value)),
    ):
        if failed:
            errors.append(name)
    if constraints.pattern:
        errors.extend(_pattern_errors(constraints.pattern, value))
    return errors


def _is_required(constraints: Constraints, value: str) -> bool:
    return constraints.required and value == ""


def _is_min_length(constraints: Constraints, value: str) -> bool:
    return constraints.min_length is not None and len(value) < constraints.min_length


def _is_max_length(constraints: Constraints, value: str) -> bool:
    return constraints.max_length is not None and len(value) > constraints.max_length


def _is_min(constraints: Constraints, value: str) -> bool:
    return constraints.min is not None and _numeric(value) < _numeric(constraints.min)


def _is_max(constraints: Constraints, value: str) -> bool:
    return constraints.max is not None and _numeric(value) > _numeric(constraints.max)


def _pattern_errors(pattern: str, value: str) -> list[str]:
    try:
        return [] if re.fullmatch(pattern, value) else ["pattern"]
    except re.error:
        return ["pattern_invalid"]


def check_field_value(field: Field, value: str) -> None:
    errors = validate_constraints(field, value)
    if errors:
        raise PageHandError(
            ErrorCode.FORM_INVALID,
            "field value is invalid",
            details={"field": field.name, "element_id": field.element_id, "errors": errors},
        )


def _numeric(value: str) -> float:
    try:
        return float(value)
    except ValueError:
        return float("nan")


def option_values(options: tuple[Option, ...]) -> set[str]:
    return {option.value or option.label for option in options}


def blank_value() -> Value:
    return Value(present=False, current=None, masked=False)
