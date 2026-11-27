"""Element attribute DTO — pure data, split out to keep model files small (A11)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Attributes:
    id: str | None = None
    name: str | None = None
    type: str | None = None
    href: str | None = None
    value: str | None = None
    checked: bool | None = None
    disabled: bool = False
    placeholder: str | None = None
    autocomplete: str | None = None
    testid: str | None = None
    role: str | None = None
    aria_label: str | None = None
    aria_labelledby: str | None = None
    label: str | None = None
    title: str | None = None
    alt: str | None = None
    class_name: str | None = None
    form: str | None = None
    accept: str | None = None
    multiple: bool = False
    pattern: str | None = None
    min: str | None = None
    max: str | None = None
    step: str | None = None
    minlength: int | None = None
    maxlength: int | None = None
