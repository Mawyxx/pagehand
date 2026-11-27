"""Raw extractor data → domain DTO mapping (one pass, no I/O)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from pagehand.domain.identity import (
    ElementDescriptor,
    element_id,
    is_generated_id,
    resolve_collisions,
    stability_for,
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
    Target,
    Value,
)
from pagehand.domain.secret import masked_item

_KIND_BY_TAG = {
    "a": "link",
    "select": "select",
    "textarea": "textarea",
    "summary": "summary",
    "option": "option",
}
_KIND_BY_INPUT = {
    "submit": "submit",
    "reset": "reset",
    "button": "button",
    "image": "button",
    "checkbox": "checkbox",
    "radio": "radio",
    "range": "range",
    "file": "file",
    "color": "color",
    "date": "date",
    "time": "time",
}


def anchor(item: dict[str, Any], *, masked: bool = False) -> tuple[str, str]:
    id_value = item.get("id")
    if id_value and not is_generated_id(str(id_value)):
        return "id", str(id_value)
    for key, kind in (
        ("testid", "testid"),
        ("name", "name"),
        ("aria_label", "aria-label"),
        ("label", "label"),
        ("href", "href"),
        ("placeholder", "placeholder"),
    ):
        if item.get(key):
            return kind, str(item[key])
    if not masked and item.get("text"):
        return "text", str(item["text"])[:80]
    return "path", str(item.get("path", ""))


def kind(item: dict[str, Any]) -> str:
    tag = str(item.get("tag", "")).lower()
    type_attr = str(item.get("type") or "").lower()
    role = str(item.get("role") or "").lower()
    if tag == "input":
        return _KIND_BY_INPUT.get(type_attr, "input")
    if tag == "button":
        return "submit" if type_attr == "submit" else "button"
    return _KIND_BY_TAG.get(tag) or role or "input"


def int_or_none(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def scoped_form_key(form_key: object, frame_id: str) -> str | None:
    """Why: identical form keys in two frames must not collide."""
    if not form_key:
        return None
    return str(form_key) if frame_id in {"", "f0"} else f"{frame_id}:{form_key}"


def _attributes(item: dict[str, Any], form_key: str | None) -> Attributes:
    return Attributes(
        id=item.get("id"),
        name=item.get("name"),
        type=item.get("type"),
        href=item.get("href"),
        value=None if item.get("masked") else item.get("value"),
        checked=item.get("checked"),
        disabled=bool(item.get("disabled", False)),
        placeholder=item.get("placeholder"),
        autocomplete=item.get("autocomplete"),
        testid=item.get("testid"),
        role=item.get("role"),
        aria_label=item.get("aria_label"),
        aria_labelledby=item.get("aria_labelledby"),
        label=item.get("label"),
        title=item.get("title"),
        alt=item.get("alt"),
        class_name=item.get("class_name"),
        form=form_key,
        accept=item.get("accept"),
        multiple=bool(item.get("multiple", False)),
        pattern=item.get("pattern"),
        min=item.get("min"),
        max=item.get("max"),
        step=item.get("step"),
        minlength=int_or_none(item.get("minlength")),
        maxlength=int_or_none(item.get("maxlength")),
    )


def _options(item: dict[str, Any], *, masked: bool = False) -> tuple[Option, ...]:
    return tuple(
        Option(
            value=None if masked else option.get("value"),
            label="" if masked else str(option.get("label", "")),
            disabled=bool(option.get("disabled", False)),
            selected=bool(option.get("selected", False)),
        )
        for option in item.get("options", [])
    )


def _constraints(item: dict[str, Any], attributes: Attributes) -> Constraints:
    return Constraints(
        required=bool(item.get("required", False)),
        min_length=attributes.minlength,
        max_length=attributes.maxlength,
        pattern=attributes.pattern,
        min=attributes.min,
        max=attributes.max,
        step=attributes.step,
        accept=attributes.accept,
        multiple=attributes.multiple,
    )


def _bindings(item: dict[str, Any], form_key: str | None) -> Bindings:
    controls = (
        tuple(str(item.get("aria_controls", "")).split()) if item.get("aria_controls") else ()
    )
    return Bindings(
        form_id=form_key,
        field_name=item.get("name"),
        label_for=item.get("id"),
        controls=tuple(control for control in controls if control),
    )


def build_element(
    item: dict[str, Any],
    ref: int,
    occurrence: int = 0,
    *,
    frame_id: str = "f0",
) -> Element:
    masked = masked_item(item)
    anchor_kind, anchor_value = anchor(item, masked=masked)
    tag = str(item.get("tag", ""))
    role = item.get("role")
    form_key = scoped_form_key(item.get("form_key"), frame_id)
    desc = ElementDescriptor(
        tag=tag,
        role=role,
        anchor_kind=anchor_kind,
        anchor_value=anchor_value,
        frame_path=frame_id,
        shadow_path=str(item.get("shadow_path") or ""),
        occurrence=occurrence,
        form_scope=str(form_key or ""),
    )
    element_id_value = element_id(desc)
    raw_value = item.get("value")
    attributes = _attributes(item, form_key)
    return Element(
        id=element_id_value,
        ref=ref,
        kind=kind(item),
        role=role,
        tag=tag,
        name=item.get("label")
        or item.get("aria_label")
        or item.get("name")
        or item.get("placeholder")
        or (None if masked else item.get("text")),
        text=str(item.get("text", "")),
        state=ElementState(
            visible=bool(item.get("visible", True)),
            in_viewport=bool(item.get("in_viewport", True)),
            enabled=not bool(item.get("disabled", False)),
            checked=item.get("checked"),
            selected=item.get("selected"),
            readonly=bool(item.get("readonly", False)),
            required=bool(item.get("required", False)),
        ),
        attributes=attributes,
        value=Value(
            present=raw_value is not None,
            current=None if masked else (str(raw_value) if raw_value is not None else None),
            masked=masked,
        ),
        constraints=_constraints(item, attributes),
        options=_options(item, masked=masked),
        bindings=_bindings(item, form_key),
        actions=actions_for(kind(item), form_key),
        target=Target(href=item.get("href")),
        frame_id=frame_id,
        stability=stability_for(anchor_kind),
        selector=item.get("path"),
    )


def actions_for(kind_value: str, form_key: object) -> tuple[ElementAction, ...]:
    if kind_value == "link":
        return (ElementAction(op="navigate"),)
    if kind_value == "submit":
        return (
            ElementAction(op="submit", form_id=str(form_key) if form_key else None),
            ElementAction(op="click"),
        )
    if kind_value in {"button", "reset"}:
        return (ElementAction(op="click"),)
    return (ElementAction(op="fill"),)


def _anchor_signature(item: dict[str, Any], frame_id: str) -> tuple[str, ...]:
    anchor_kind, anchor_value = anchor(item)
    return (
        frame_id,
        str(item.get("shadow_path") or ""),
        str(item.get("tag", "")),
        str(item.get("role") or ""),
        anchor_kind,
        anchor_value,
        str(item.get("form_key") or ""),
    )


def build_elements(
    raw_elements: list[dict[str, Any]],
    limit: int,
    frame_id: str = "f0",
    start_ref: int = 0,
) -> list[Element]:
    seen: dict[tuple[str, ...], int] = {}
    elements: list[Element] = []
    for index, item in enumerate(raw_elements[:limit]):
        signature = _anchor_signature(item, frame_id)
        occurrence = seen.get(signature, 0)
        seen[signature] = occurrence + 1
        elements.append(build_element(item, start_ref + index + 1, occurrence, frame_id=frame_id))
    ids = resolve_collisions([element.id for element in elements])
    return [replace(element, id=ids[index]) for index, element in enumerate(elements)]


def build_form_descriptors(
    raw_forms: list[dict[str, Any]], frame_id: str = "f0"
) -> tuple[FormDescriptor, ...]:
    return tuple(
        FormDescriptor(
            key=str(scoped_form_key(item.get("key"), frame_id)),
            id=item.get("id"),
            name=item.get("name"),
            action=item.get("action"),
            method=item.get("method"),
            enctype=item.get("enctype"),
            novalidate=bool(item.get("novalidate", False)),
        )
        for item in raw_forms
    )
